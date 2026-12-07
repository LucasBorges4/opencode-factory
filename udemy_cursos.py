#!/usr/bin/env python3
"""
Exporta todos os cursos da sua conta Udemy com descrição e "o que você vai aprender".

Endpoints usados (os mesmos que a página "Meu aprendizado" chama):
  - GET /api-2.0/users/me/subscribed-courses/      -> lista dos cursos matriculados
  - GET /api-2.0/courses/{id}/                     -> detalhes (descrição, objetivos, categoria...)
  - GET /api-2.0/courses/{id}/subscriber-curriculum-items/  -> seções e aulas (opcional)

Autenticação
------------
Com a Udemy aberta e logada no navegador: DevTools (F12) > Application > Cookies >
https://www.udemy.com > copie o valor do cookie "access_token". Depois:

    export UDEMY_ACCESS_TOKEN="valor_copiado"         # Linux/macOS
    set UDEMY_ACCESS_TOKEN=valor_copiado              # Windows (cmd)

Se der erro 403 (Cloudflare), copie também o cabeçalho Cookie inteiro de uma
requisição da aba Network e use UDEMY_COOKIE="...", e instale curl_cffi
(pip install curl_cffi), que imita o navegador.
O token dá acesso à sua conta: não compartilhe nem salve no código.

Uso
---
    pip install requests openpyxl          # curl_cffi é opcional
    python udemy_cursos.py                         # todos os cursos
    python udemy_cursos.py --limite 20             # teste rápido
    python udemy_cursos.py --curriculo             # inclui seções e aulas
    python udemy_cursos.py --categoria "TI e software" --status em-andamento

Saída: pasta "saida_udemy/" com cursos.csv, cursos.jsonl e cursos.xlsx (uma aba por
categoria). Os detalhes ficam em cache em saida_udemy/cache/, então dá para
interromper e rodar de novo sem refazer o que já baixou.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

BASE = "https://www.udemy.com"

try:  # curl_cffi passa melhor pelo Cloudflare
    from curl_cffi import requests as http  # type: ignore
    _IMPERSONATE = {"impersonate": "chrome"}
except ImportError:
    import requests as http  # type: ignore
    _IMPERSONATE = {}

CAMPOS_LISTA = ",".join([
    "title", "url", "visible_instructors", "completion_ratio", "content_info_short",
    "num_published_lectures", "locale", "avg_rating", "enrollment_time",
    "last_accessed_time", "is_practice_test_course", "archive_time",
])

# Vários nomes possíveis: a API devolve os que existirem e ignora os outros.
CAMPOS_DETALHE = ",".join([
    "title", "headline", "description", "objectives", "objectives_summary",
    "what_you_will_learn_data", "prerequisites", "requirements_data",
    "target_audiences", "who_should_attend_data", "primary_category",
    "primary_subcategory", "content_info", "instructional_level", "locale",
    "num_subscribers", "avg_rating", "last_update_date", "published_time",
])


# --------------------------------------------------------------------- HTTP
class Cliente:
    def __init__(self, token: str | None, cookie: str | None, pausa: float):
        self.s = http.Session()
        self.s.headers.update({
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "pt-BR,pt;q=0.9",
            "Referer": f"{BASE}/home/my-courses/learning/",
        })
        if token:
            self.s.headers["Authorization"] = f"Bearer {token}"
            self.s.headers["X-Udemy-Authorization"] = f"Bearer {token}"
        if cookie:
            self.s.headers["Cookie"] = cookie
        elif token:
            self.s.headers["Cookie"] = f"access_token={token}"
        self.pausa = pausa
        self._lock = threading.Lock()
        self._ultimo = 0.0

    def get(self, caminho: str, params: dict | None = None, tentativas: int = 5) -> dict:
        url = caminho if caminho.startswith("http") else BASE + caminho
        ultimo_erro = ""
        for i in range(tentativas):
            with self._lock:  # limita o ritmo entre as threads
                espera = self._ultimo + self.pausa - time.time()
                if espera > 0:
                    time.sleep(espera)
                self._ultimo = time.time()
            try:
                r = self.s.get(url, params=params, timeout=30, **_IMPERSONATE)
            except Exception as e:  # rede instável
                time.sleep(2 ** i)
                ultimo_erro = str(e)
                continue
            if r.status_code == 200:
                return r.json()
            if r.status_code in (401, 403):
                raise SystemExit(
                    f"Erro {r.status_code} em {url}. O token expirou ou o Cloudflare bloqueou. "
                    "Copie de novo o access_token (ou o Cookie inteiro em UDEMY_COOKIE) "
                    "e/ou instale curl_cffi.")
            if r.status_code == 404:
                return {}
            ultimo_erro = f"HTTP {r.status_code}"
            time.sleep(int(r.headers.get("Retry-After", 0) or 0) or 2 ** i)
        raise RuntimeError(f"Falhou após {tentativas} tentativas: {url} ({ultimo_erro})")


# ------------------------------------------------------------------ helpers
def texto_limpo(h: str | None) -> str:
    if not h:
        return ""
    h = re.sub(r"<\s*(br|/p|/li|/h\d)\s*/?>", "\n", h, flags=re.I)
    h = re.sub(r"<li[^>]*>", "• ", h, flags=re.I)
    h = re.sub(r"<[^>]+>", "", h)
    h = html.unescape(h)
    return re.sub(r"\n\s*\n+", "\n", h).strip()


def lista(v) -> list[str]:
    """Normaliza listas que vêm como ['a','b'] ou {'items': [...]}."""
    if not v:
        return []
    if isinstance(v, dict):
        v = v.get("items") or v.get("data") or []
    return [texto_limpo(x if isinstance(x, str) else str(x)) for x in v if x]


def status(p: float) -> str:
    return "Concluído" if p >= 100 else "Em andamento" if p > 0 else "Não iniciado"


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


# ------------------------------------------------------------------- etapas
def listar_cursos(c: Cliente, limite: int | None) -> list[dict]:
    cursos, pagina = [], 1
    while True:
        j = c.get("/api-2.0/users/me/subscribed-courses/", {
            "page": pagina, "page_size": 100, "ordering": "-last_accessed",
            "fields[course]": CAMPOS_LISTA, "fields[user]": "display_name",
            "fields[locale]": "title",
        })
        cursos += j.get("results", [])
        print(f"  lista: {len(cursos)}/{j.get('count')}", end="\r")
        if not j.get("next") or (limite and len(cursos) >= limite):
            break
        pagina += 1
    print()
    return cursos[:limite] if limite else cursos


def detalhes(c: Cliente, cid: int, cache: Path, curriculo: bool) -> dict:
    arq = cache / f"{cid}.json"
    if arq.exists():
        d = json.loads(arq.read_text(encoding="utf-8"))
        if not curriculo or "_curriculo" in d:
            return d
    else:
        d = c.get(f"/api-2.0/courses/{cid}/", {
            "fields[course]": CAMPOS_DETALHE,
            "fields[course_category]": "title",
            "fields[course_subcategory]": "title",
            "fields[locale]": "title",
        })
    if curriculo and "_curriculo" not in d:
        itens, url = [], f"/api-2.0/courses/{cid}/subscriber-curriculum-items/"
        params = {"page_size": 200, "fields[chapter]": "title,object_index",
                  "fields[lecture]": "title,object_index",
                  "fields[quiz]": "title,object_index",
                  "fields[practice]": "title,object_index"}
        while url:
            j = c.get(url, params)
            itens += j.get("results", [])
            url, params = j.get("next"), None
        secoes, atual = [], None
        for it in itens:
            if it.get("_class") == "chapter":
                atual = {"secao": it.get("title", ""), "aulas": []}
                secoes.append(atual)
            else:
                if atual is None:
                    atual = {"secao": "(sem seção)", "aulas": []}
                    secoes.append(atual)
                atual["aulas"].append(it.get("title", ""))
        d["_curriculo"] = secoes
    arq.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    return d


def montar_linha(base: dict, d: dict) -> dict:
    p = base.get("completion_ratio") or 0
    aprender = (lista(d.get("objectives")) or lista(d.get("what_you_will_learn_data"))
                or lista(d.get("objectives_summary")))
    requisitos = lista(d.get("prerequisites")) or lista(d.get("requirements_data"))
    publico = lista(d.get("target_audiences")) or lista(d.get("who_should_attend_data"))
    cur = d.get("_curriculo")
    return {
        "id": base["id"],
        "titulo": base.get("title", ""),
        "categoria": (d.get("primary_category") or {}).get("title", ""),
        "subcategoria": (d.get("primary_subcategory") or {}).get("title", ""),
        "subtitulo": d.get("headline", ""),
        "o_que_vai_aprender": "\n".join(f"• {x}" for x in aprender),
        "descricao": texto_limpo(d.get("description")),
        "requisitos": "\n".join(f"• {x}" for x in requisitos),
        "publico_alvo": "\n".join(f"• {x}" for x in publico),
        "nivel": d.get("instructional_level", ""),
        "instrutores": "; ".join(i.get("display_name", "") for i in base.get("visible_instructors") or []),
        "tipo": "Simulado" if base.get("is_practice_test_course") else "Curso",
        "status": status(p),
        "progresso_pct": p,
        "duracao": base.get("content_info_short", ""),
        "aulas": base.get("num_published_lectures", ""),
        "idioma": (base.get("locale") or {}).get("title", ""),
        "nota": round(base["avg_rating"], 2) if base.get("avg_rating") else "",
        "matricula": (base.get("enrollment_time") or "")[:10],
        "ultimo_acesso": (base.get("last_accessed_time") or "")[:10],
        "arquivado": "Sim" if base.get("archive_time") else "Não",
        "secoes": "\n".join(s["secao"] for s in cur) if cur else "",
        "num_secoes": len(cur) if cur else "",
        "link": f"{BASE}{base['url']}" if base.get("url") else
                f"{BASE}/course-dashboard-redirect/?course_id={base['id']}",
        "_curriculo": cur,
    }


def salvar(linhas: list[dict], pasta: Path) -> None:
    colunas = [k for k in linhas[0] if not k.startswith("_")]
    with open(pasta / "cursos.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=colunas, extrasaction="ignore")
        w.writeheader()
        w.writerows(linhas)
    with open(pasta / "cursos.jsonl", "w", encoding="utf-8") as f:
        for l in linhas:
            f.write(json.dumps(l, ensure_ascii=False) + "\n")

    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
    except ImportError:
        print("openpyxl não instalado: gerei só CSV e JSONL.")
        return

    wb = Workbook()
    resumo = wb.active
    resumo.title = "Resumo"
    resumo.append(["Categoria", "Cursos", "Em andamento", "Concluídos", "Não iniciados", "Simulados"])
    grupos: dict[str, list[dict]] = {}
    for l in linhas:
        grupos.setdefault(l["categoria"] or "Sem categoria", []).append(l)
    for cat, ls in sorted(grupos.items(), key=lambda x: -len(x[1])):
        resumo.append([cat, len(ls), sum(l["status"] == "Em andamento" for l in ls),
                       sum(l["status"] == "Concluído" for l in ls),
                       sum(l["status"] == "Não iniciado" for l in ls),
                       sum(l["tipo"] == "Simulado" for l in ls)])
    resumo.append(["TOTAL", len(linhas), sum(l["status"] == "Em andamento" for l in linhas),
                   sum(l["status"] == "Concluído" for l in linhas),
                   sum(l["status"] == "Não iniciado" for l in linhas),
                   sum(l["tipo"] == "Simulado" for l in linhas)])

    larguras = {"titulo": 50, "subtitulo": 50, "o_que_vai_aprender": 70, "descricao": 90,
                "requisitos": 45, "publico_alvo": 45, "secoes": 50, "instrutores": 30,
                "link": 40}
    cab = PatternFill("solid", fgColor="5624D0")

    def aba(nome: str, ls: list[dict]):
        ws = wb.create_sheet(re.sub(r"[\[\]\*\?/\\:]", "-", nome)[:31])
        ws.append(colunas)
        for l in ls:
            ws.append([str(l[k])[:32000] if isinstance(l[k], str) else l[k] for k in colunas])
        for i, k in enumerate(colunas, 1):
            col = ws.cell(row=1, column=i).column_letter
            ws.column_dimensions[col].width = larguras.get(k, 14)
            ws.cell(row=1, column=i).font = Font(bold=True, color="FFFFFF")
            ws.cell(row=1, column=i).fill = cab
        for row in ws.iter_rows(min_row=2):
            for cel in row:
                cel.alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "C2"
        ws.auto_filter.ref = ws.dimensions

    for ws_ in [resumo]:
        for cel in ws_[1]:
            cel.font = Font(bold=True, color="FFFFFF")
            cel.fill = cab
        ws_.column_dimensions["A"].width = 34
    aba("Todos os cursos", linhas)
    for cat, ls in sorted(grupos.items(), key=lambda x: -len(x[1])):
        aba(cat, ls)
    wb.save(pasta / "cursos.xlsx")


# --------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser(description="Exporta seus cursos da Udemy com descrição e conteúdo.")
    ap.add_argument("--limite", type=int, help="processa só os N primeiros (por último acesso)")
    ap.add_argument("--curriculo", action="store_true", help="baixa também seções e aulas")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--pausa", type=float, default=0.25, help="segundos entre requisições")
    ap.add_argument("--categoria", help='filtra pela categoria, ex.: "Desenvolvimento"')
    ap.add_argument("--status", choices=["concluido", "em-andamento", "nao-iniciado"])
    ap.add_argument("--busca", help="filtra por texto no título, descrição ou objetivos")
    ap.add_argument("--incluir-arquivados", action="store_true")
    ap.add_argument("--saida", default="saida_udemy")
    a = ap.parse_args()

    token, cookie = os.getenv("UDEMY_ACCESS_TOKEN"), os.getenv("UDEMY_COOKIE")
    if not token and not cookie:
        sys.exit("Defina UDEMY_ACCESS_TOKEN (ou UDEMY_COOKIE). Veja as instruções no topo do arquivo.")

    pasta = Path(a.saida)
    cache = pasta / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    c = Cliente(token, cookie, a.pausa)

    print("Listando cursos matriculados...")
    cursos = listar_cursos(c, a.limite)
    if not a.incluir_arquivados:
        cursos = [x for x in cursos if not x.get("archive_time")]
    print(f"{len(cursos)} cursos. Baixando detalhes...")

    linhas, erros = [], []
    with ThreadPoolExecutor(max_workers=a.threads) as ex:
        futs = {ex.submit(detalhes, c, x["id"], cache, a.curriculo): x for x in cursos}
        for n, f in enumerate(as_completed(futs), 1):
            base = futs[f]
            try:
                linhas.append(montar_linha(base, f.result()))
            except SystemExit:
                raise
            except Exception as e:
                erros.append((base["id"], str(e)))
            print(f"  detalhes: {n}/{len(cursos)}  erros: {len(erros)}", end="\r")
    print()

    ordem = {x["id"]: i for i, x in enumerate(cursos)}
    linhas.sort(key=lambda l: ordem[l["id"]])

    st = {"concluido": "Concluído", "em-andamento": "Em andamento", "nao-iniciado": "Não iniciado"}
    if a.categoria:
        linhas = [l for l in linhas if l["categoria"].lower() == a.categoria.lower()]
    if a.status:
        linhas = [l for l in linhas if l["status"] == st[a.status]]
    if a.busca:
        b = a.busca.lower()
        linhas = [l for l in linhas if b in (l["titulo"] + l["descricao"] + l["o_que_vai_aprender"]).lower()]

    if not linhas:
        sys.exit("Nenhum curso depois dos filtros.")
    salvar(linhas, pasta)
    print(f"Pronto: {len(linhas)} cursos em {pasta.resolve()}")
    if erros:
        (pasta / "erros.txt").write_text("\n".join(f"{i}\t{e}" for i, e in erros), encoding="utf-8")
        print(f"{len(erros)} cursos falharam (veja erros.txt); rode de novo para tentar só esses.")


if __name__ == "__main__":
    main()
