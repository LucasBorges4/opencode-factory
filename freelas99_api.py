#!/usr/bin/env python3
"""
99Freelas -> JSON
=================
O 99Freelas não tem API pública: a lista de projetos é HTML renderizado no
servidor. Este script lê esse HTML e devolve JSON, de três formas:

  1) CLI          python freelas99_api.py buscar --q python --paginas 3
  2) Monitor      python freelas99_api.py monitorar --q "landing page" --intervalo 300
  3) API local    python freelas99_api.py servir --porta 8099
                  GET http://localhost:8099/projects?q=python&categoria=web-mobile-e-software&page=1
                  GET http://localhost:8099/project/<slug-ou-url>

Dependências: pip install requests beautifulsoup4

Parâmetros de busca aceitos pelo site (vistos no JS da página /projects):
  q, order (ex.: mais-recentes), categoria, sub-categorias, tipos-projeto,
  data-da-publicacao, ranking, niveis-experiencia, projetos-visualizados,
  projetos-com-proposta-enviada, projetos-nao-exclusivos, page

O feed é público (funciona sem login). Seja gentil: o script espera entre
requisições e não deve rodar em intervalos curtos.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE = "https://www.99freelas.com.br"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; freelas99-feed/1.0)",
    "Accept-Language": "pt-BR,pt;q=0.9",
}
PAUSA = 1.5  # segundos entre páginas
FILTROS = [
    "q", "order", "categoria", "sub-categorias", "tipos-projeto",
    "data-da-publicacao", "ranking", "niveis-experiencia",
    "projetos-visualizados", "projetos-com-proposta-enviada",
    "projetos-nao-exclusivos",
]

session = requests.Session()
session.headers.update(HEADERS)


def _txt(el) -> str:
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip() if el else ""


def _int(pat: str, s: str):
    m = re.search(pat, s)
    return int(m.group(1)) if m else None


def parse_item(li) -> dict:
    info = _txt(li.select_one("p.information"))
    partes = [p.strip() for p in info.split("|")]
    titulo_a = li.select_one("h1.title a")
    href = titulo_a.get("href", "") if titulo_a else ""
    url = urljoin(BASE, href.split("?")[0])

    ts = li.select_one("b.datetime")
    publicado = None
    if ts and ts.get("cp-datetime", "").isdigit():
        publicado = datetime.fromtimestamp(int(ts["cp-datetime"]) / 1000, tz=timezone.utc).isoformat()

    cliente_el = li.select_one("p.client")
    cliente = _txt(cliente_el).replace("Cliente:", "").strip()
    cliente = re.sub(r"\((\d+ avalia\w+|Sem feedback)\)", "", cliente).strip()
    avaliacoes = _int(r"\((\d+) avalia", _txt(cliente_el))

    flags = [(f.get("title") or f.get("data-tooltip") or "").strip() for f in li.select("div.flags > *")]
    flags = [f for f in flags if f]
    classes = li.get("class", [])

    desc_el = li.select_one("div.description")
    if desc_el:
        for s in desc_el.select("span.read-more, span.read-less, a.more-link, a.less-link"):
            s.decompose()

    return {
        "id": int(li["data-id"]) if li.get("data-id", "").isdigit() else li.get("data-id"),
        "titulo": _txt(li.select_one("h1.title")),
        "url": url,
        "categoria": partes[0] if partes else None,
        "nivel": partes[1] if len(partes) > 1 else None,
        "publicado_em": publicado,
        "publicado_texto": _txt(ts),
        "tempo_restante": _txt(li.select_one("b.datetime-restante")) or None,
        "propostas": _int(r"Propostas:\s*(\d+)", info),
        "interessados": _int(r"Interessados:\s*(\d+)", info),
        "descricao": _txt(desc_el),
        "cliente": cliente or None,
        "cliente_avaliacoes": avaliacoes,
        "destaque": "destaque" in classes,
        "urgente": any("Urgente" in f for f in flags),
        "exclusivo": any("Exclusivo" in f for f in flags),
        "flags": flags,
    }


def buscar_pagina(params: dict, page: int = 1) -> tuple[list[dict], int | None]:
    p = {k: v for k, v in params.items() if v not in (None, "")}
    p["page"] = page
    r = session.get(f"{BASE}/projects", params=p, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    itens = [parse_item(li) for li in soup.select("li.result-item")]
    paginas = [int(e["data-page"]) for e in soup.select("[data-page]") if e.get("data-page", "").isdigit()]
    return itens, (max(paginas) if paginas else None)


def buscar(params: dict, paginas: int = 1) -> list[dict]:
    todos, vistos = [], set()
    for page in range(1, paginas + 1):
        itens, ultima = buscar_pagina(params, page)
        for it in itens:
            if it["id"] not in vistos:
                vistos.add(it["id"])
                todos.append(it)
        if not itens or (ultima and page >= ultima):
            break
        time.sleep(PAUSA)
    return todos


def detalhe(slug_ou_url: str) -> dict:
    url = slug_ou_url if slug_ou_url.startswith("http") else f"{BASE}/project/{slug_ou_url.strip('/')}"
    r = session.get(url, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    return {
        "url": url,
        "titulo": _txt(soup.select_one(".nomeProjeto")),
        "descricao": _txt(soup.select_one(".project-description")),
        "publicado": _txt(soup.select_one(".data-hora")),
        "tempo_restante": _txt(soup.select_one(".datetime-restante")) or None,
        "valor_minimo": _txt(soup.select_one(".valor-minimo")) or None,
        "info_adicionais": _txt(soup.select_one(".info-adicionais")) or None,
        "cliente": _txt(soup.select_one(".info-usuario-nome")) or None,
        "atividades_cliente": _txt(soup.select_one(".container-atividades-cliente")) or None,
    }


# ---------------------------------------------------------------- CLI
def _params(ns) -> dict:
    return {k: getattr(ns, k.replace("-", "_"), None) for k in FILTROS}


def cmd_buscar(ns):
    dados = buscar(_params(ns), ns.paginas)
    if ns.max_propostas is not None:
        dados = [d for d in dados if (d["propostas"] or 0) <= ns.max_propostas]
    saida = json.dumps(dados, ensure_ascii=False, indent=2)
    if ns.saida:
        Path(ns.saida).write_text(saida, encoding="utf-8")
        print(f"{len(dados)} projetos salvos em {ns.saida}", file=sys.stderr)
    else:
        print(saida)


def cmd_monitorar(ns):
    estado = Path(ns.estado)
    vistos = set(json.loads(estado.read_text())) if estado.exists() else set()
    primeira = not vistos
    print(f"Monitorando a cada {ns.intervalo}s (Ctrl+C para sair)", file=sys.stderr)
    while True:
        try:
            novos = [p for p in buscar(_params(ns), ns.paginas) if p["id"] not in vistos]
            for p in novos:
                vistos.add(p["id"])
                if not primeira:
                    print(json.dumps(p, ensure_ascii=False), flush=True)
                    if ns.webhook:
                        session.post(ns.webhook, json=p, timeout=15)
            estado.write_text(json.dumps(sorted(vistos)))
            if primeira:
                print(f"{len(vistos)} projetos atuais registrados; avisarei só dos novos.", file=sys.stderr)
                primeira = False
        except Exception as e:  # rede instável, mudança de layout etc.
            print(f"erro: {e}", file=sys.stderr)
        time.sleep(max(ns.intervalo, 60))


def cmd_servir(ns):
    class H(BaseHTTPRequestHandler):
        def _json(self, code, obj):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            qs = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/projects":
                    page = int(qs.pop("page", 1))
                    itens, ultima = buscar_pagina(qs, page)
                    self._json(200, {"page": page, "ultima_pagina": ultima, "itens": itens})
                elif u.path.startswith("/project/"):
                    self._json(200, detalhe(u.path[len("/project/"):]))
                else:
                    self._json(404, {"erro": "use /projects ou /project/<slug>"})
            except Exception as e:
                self._json(502, {"erro": str(e)})

    print(f"API em http://localhost:{ns.porta}/projects", file=sys.stderr)
    ThreadingHTTPServer(("127.0.0.1", ns.porta), H).serve_forever()


def main():
    ap = argparse.ArgumentParser(description="Feed de projetos do 99Freelas em JSON")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def filtros(p):
        p.add_argument("--q", help="palavra-chave")
        p.add_argument("--order", help="ex.: mais-recentes")
        p.add_argument("--categoria", help="slug, ex.: web-mobile-e-software")
        p.add_argument("--sub-categorias")
        p.add_argument("--tipos-projeto")
        p.add_argument("--data-da-publicacao")
        p.add_argument("--ranking")
        p.add_argument("--niveis-experiencia")
        p.add_argument("--projetos-nao-exclusivos")
        p.add_argument("--paginas", type=int, default=1)

    b = sub.add_parser("buscar"); filtros(b)
    b.add_argument("--max-propostas", type=int, help="só projetos com até N propostas")
    b.add_argument("--saida", help="arquivo .json")
    b.set_defaults(f=cmd_buscar)

    m = sub.add_parser("monitorar"); filtros(m)
    m.add_argument("--intervalo", type=int, default=300, help="segundos (mín. 60)")
    m.add_argument("--estado", default="vistos.json")
    m.add_argument("--webhook", help="URL para POST de cada projeto novo (Discord/Slack/n8n...)")
    m.set_defaults(f=cmd_monitorar, order="mais-recentes")

    s = sub.add_parser("servir")
    s.add_argument("--porta", type=int, default=8099)
    s.set_defaults(f=cmd_servir)

    ns = ap.parse_args()
    ns.f(ns)


if __name__ == "__main__":
    main()
