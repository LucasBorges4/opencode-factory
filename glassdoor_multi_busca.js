/*
 * Glassdoor BR – Multi-busca de vagas + tabela de mercado (com descrição/atribuições)
 * Uso: abra qualquer página de www.glassdoor.com.br, cole este script no
 * Console (F12) ou salve como Snippet no DevTools e execute. Abre um painel
 * flutuante; as chamadas usam a sessão/cookies do próprio navegador.
 *
 * ENDPOINTS MAPEADOS (same-origin, sem token extra):
 *
 * 1) Busca de vagas (BFF Next.js)
 *    POST /job-search-next/bff/jobSearchResultsQuery   (Content-Type: application/json)
 *    { "keyword":"desenvolvedor", "locationId":36, "locationType":"COUNTRY",  // CITY|STATE|METRO|COUNTRY
 *      "numJobsToShow":30, "pageNumber":1, "pageCursor":"<cursor p/ pág>=2>",
 *      "filterParams":[{"filterKey":"remoteWorkType","values":"1"}], "excludeJobListingIds":[],
 *      "includeIndeedJobAttributes":false, "originalPageUrl":"...", "pageType":"SERP",
 *      "parameterUrlInput":"", "queryString":"", "seoFriendlyUrlInput":"", "seoUrl":false }
 *    Resposta: data.jobListings.{totalJobsCount, jobListings[].jobview.{header,job},
 *              paginationCursors[{pageNumber,cursor}], filterOptions (JSON string)}
 *    filterKey: remoteWorkType(1) · fromAge(1|3|7|14|30) · seniorityType(internship|entrylevel|
 *      midseniorlevel|director|executive) · jobTypeIndeed(5QWDV=CLT,T65DZ=PJ,VDTG7=Estágio,
 *      CF3CP=Integral,T9BXE=Temporário) · sortBy(date_desc|date_asc) · minSalary/maxSalary(anual) ·
 *      minRating · employerSizes(1..5) · cityId · companyId · sgocId · industryNId · radius · applicationType
 *
 * 2) Detalhe da vaga (descrição completa) – página SSR com JSON-LD schema.org/JobPosting
 *    GET /job-listing/x-JV_KO0,1.htm?jl=<listingId>     (o slug é ignorado; basta o jl)
 *    <script type="application/ld+json"> -> {title, description(HTML), datePosted, validThrough,
 *      employmentType, educationRequirements, experienceRequirements, baseSalary, jobBenefits, industry}
 *
 * 3) Autocomplete de localização
 *    GET /autocomplete/location?locationTypeFilters=CITY,STATE,COUNTRY&caller=jobs&term=Recife
 *    -> [{locationId, locationType: C|S|M|N, label}]   (Brasil = 36 / COUNTRY)
 *
 * 4) Tracking (ignorar): POST /graph (mutation uilTrackingMutation)
 */
(() => {
  if (!/glassdoor\./.test(location.hostname)) { alert('Abra uma página do glassdoor.com.br primeiro.'); return; }
  document.getElementById('gdmb-panel')?.remove();

  const API = '/job-search-next/bff/jobSearchResultsQuery';
  const LOC_TYPE = { C: 'CITY', S: 'STATE', M: 'METRO', N: 'COUNTRY' };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const locCache = {};
  const detailCache = {};

  async function resolveLocation(term) {
    term = (term || '').trim();
    if (!term || /^brasil$/i.test(term)) return { id: 36, type: 'COUNTRY', label: 'Brasil' };
    if (locCache[term]) return locCache[term];
    const r = await fetch('/autocomplete/location?locationTypeFilters=CITY,STATE,COUNTRY&caller=jobs&term=' + encodeURIComponent(term));
    const arr = await r.json();
    const hit = arr.find((l) => l.countryId === 36) || arr[0];
    if (!hit) throw new Error('Local não encontrado: ' + term);
    return (locCache[term] = { id: hit.locationId, type: LOC_TYPE[hit.locationType] || 'CITY', label: hit.label });
  }

  async function searchPage(keyword, loc, filters, pageNumber, cursor) {
    const body = {
      excludeJobListingIds: [], filterParams: filters, includeIndeedJobAttributes: false,
      keyword, locationId: loc.id, locationType: loc.type, numJobsToShow: 30,
      originalPageUrl: location.href, pageNumber, pageType: 'SERP',
      parameterUrlInput: '', queryString: '', seoFriendlyUrlInput: '', seoUrl: false,
    };
    if (cursor) body.pageCursor = cursor;
    const r = await fetch(API, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const j = await r.json();
    if (!j.data?.jobListings) throw new Error('Resposta inesperada: ' + JSON.stringify(j.errors || j).slice(0, 200));
    return j.data.jobListings;
  }

  // ---------- descrição ----------
  function htmlToText(html) {
    const d = new DOMParser().parseFromString('<div>' + (html || '') + '</div>', 'text/html');
    d.querySelectorAll('li').forEach((li) => li.prepend('• '));
    d.querySelectorAll('br').forEach((b) => b.replaceWith('\n'));
    d.querySelectorAll('p,div,li,h1,h2,h3,h4,h5,h6,ul,ol,tr').forEach((e) => e.append('\n'));
    return d.body.textContent.replace(/ /g, ' ').replace(/[ \t]+/g, ' ').replace(/ *\n */g, '\n').replace(/\n{3,}/g, '\n\n').trim();
  }

  const SECTIONS = {
    atribuicoes: /^(principais\s+)?(atribui[cç][oõ]es|responsabilidades|atividades|o que (voc[eê]|vc) (vai|ir[aá]) fazer|suas (atividades|responsabilidades|miss[oõ]es)|desafios|seus desafios|principais desafios|como ser[aá] (o|seu) dia|no dia a dia|dia a dia|o que esperamos que voc[eê] fa[cç]a|miss[aã]o do cargo|descri[cç][aã]o das atividades|responsibilities|what you('ll| will) do|key responsibilities|your role)\b/i,
    requisitos: /^(requisitos|requerimentos|pr[eé]-?requisitos|qualifica[cç][oõ]es|o que (esperamos|buscamos|procuramos)( de voc[eê])?|o que voc[eê] precisa|o que [eé] (necess[aá]rio|importante)|perfil( desejado| procurado)?|conhecimentos|compet[eê]ncias|forma[cç][aã]o|experi[eê]ncia|necess[aá]rio|obrigat[oó]rio|desej[aá]vel|diferenciais|ser[aá] um diferencial|requirements|qualifications|nice to have|must have)\b/i,
    beneficios: /^(benef[ií]cios|o que oferecemos|oferecemos|remunera[cç][aã]o e benef[ií]cios|vantagens|benefits|what we offer|perks)\b/i,
    other: /^(sobre (a|n[oó]s|o)|quem somos|local de trabalho|hor[aá]rio|jornada|modelo de trabalho|informa[cç][oõ]es adicionais|etapas do processo|about us)\b/i,
  };

  function splitSections(text) {
    const out = { atribuicoes: [], requisitos: [], beneficios: [] };
    let cur = null;
    for (let line of text.split('\n')) {
      const clean = line.replace(/^[•\-–*#\d.)\s]+/, '').trim();
      if (!clean) continue;
      let hit = null;
      if (clean.length <= 90) for (const [k, re] of Object.entries(SECTIONS)) if (re.test(clean)) { hit = k; break; }
      if (hit) {
        cur = hit === 'other' ? null : hit;
        // "Responsabilidades: texto na mesma linha"
        const rest = clean.split(/:\s*/).slice(1).join(': ').trim();
        if (cur && rest.length > 3) out[cur].push(rest);
        continue;
      }
      if (cur) out[cur].push(line.trim());
    }
    return Object.fromEntries(Object.entries(out).map(([k, v]) => [k, v.join('\n').trim()]));
  }

  const SKILLS = ['Python','SQL','Java','JavaScript','TypeScript','Node','React','Angular','Vue','C#','.NET','PHP','Go','Kotlin','Swift','Flutter','AWS','Azure','GCP','Docker','Kubernetes','Terraform','Linux','Git','CI/CD','Spark','Databricks','Airflow','Kafka','Snowflake','Power BI','Tableau','Looker','Excel','Pandas','Machine Learning','LLM','ETL','Scrum','Kanban','Jira','SAP','Salesforce','ServiceNow','Figma','API','REST','Microservices','Inglês','Espanhol'];
  const skillRe = SKILLS.map((s) => [s, new RegExp('(^|[^\\w])' + s.replace(/[.*+?^${}()|[\]\\#/]/g, '\\$&') + '(?![\\w])', 'i')]);
  const findSkills = (t) => skillRe.filter(([, re]) => re.test(t)).map(([s]) => s);

  async function fetchDetail(listingId) {
    if (!listingId) return null;
    if (detailCache[listingId]) return detailCache[listingId];
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        const r = await fetch('/job-listing/x-JV_KO0,1.htm?jl=' + listingId, { credentials: 'include' });
        if (r.status === 429) { await sleep(3000 * (attempt + 1)); continue; }
        const html = await r.text();
        const doc = new DOMParser().parseFromString(html, 'text/html');
        const jp = [...doc.querySelectorAll('script[type="application/ld+json"]')]
          .map((s) => { try { return JSON.parse(s.textContent); } catch { return null; } })
          .flat().find((x) => x && x['@type'] === 'JobPosting');
        if (!jp) return (detailCache[listingId] = { erro: 'sem JobPosting' });
        const text = htmlToText(jp.description);
        const sec = splitSections(text);
        const arr = (v) => (Array.isArray(v) ? v : v ? [v] : []);
        return (detailCache[listingId] = {
          descricao: text,
          atribuicoes: sec.atribuicoes,
          requisitos: sec.requisitos,
          beneficios: sec.beneficios || (typeof jp.jobBenefits === 'string' ? jp.jobBenefits : ''),
          competencias: findSkills(text).join(', '),
          tipo_contrato: arr(jp.employmentType).join(', '),
          escolaridade: arr(jp.educationRequirements).map((e) => e.credentialCategory || e).join(', '),
          experiencia_meses: jp.experienceRequirements?.monthsOfExperience ?? '',
          data_publicacao: (jp.datePosted || '').slice(0, 10),
          valida_ate: (jp.validThrough || '').slice(0, 10),
        });
      } catch (e) { await sleep(1500); }
    }
    return { erro: 'falha ao carregar' };
  }

  async function pool(items, n, fn) {
    let i = 0;
    await Promise.all(Array.from({ length: n }, async () => { while (i < items.length) { const k = i++; await fn(items[k], k); await sleep(250); } }));
  }

  // ---------- mapeamento ----------
  function toMonthly(v, period) {
    if (v == null) return null;
    if (period === 'ANNUAL') return v / 12;
    if (period === 'HOURLY') return v * 220;
    if (period === 'DAILY') return v * 22;
    if (period === 'WEEKLY') return v * 4.33;
    return v;
  }

  function mapJob(role, h, j) {
    const p = h.payPeriodAdjustedPay || {};
    const m = (x) => { const v = toMonthly(x, h.payPeriod); return v == null ? null : Math.round(v); };
    return {
      cargo_buscado: role,
      titulo: h.jobTitleText || j?.jobTitleText || '',
      empresa: h.employerNameFromSearch || h.employer?.shortName || '',
      local: h.locationName || '',
      remoto: /remoto|remote/i.test(h.locationName || '') ? 'sim' : 'não',
      titulo_normalizado: h.normalizedJobTitle || h.goc || '',
      salario_min_mes: m(p.p10), salario_med_mes: m(p.p50), salario_max_mes: m(p.p90),
      moeda: h.payCurrency || '', periodo_original: h.payPeriod || '',
      fonte_salario: h.salarySource || '',
      dias_publicada: h.ageInDays ?? '',
      candidatura_facil: h.easyApply ? 'sim' : 'não',
      patrocinada: h.isSponsoredJob ? 'sim' : 'não',
      listing_id: j?.listingId || '',
      link: h.seoJobLink || '',
    };
  }

  const median = (a) => { if (!a.length) return null; const s = [...a].sort((x, y) => x - y); const k = s.length >> 1; return s.length % 2 ? s[k] : Math.round((s[k - 1] + s[k]) / 2); };
  const top = (arr, n) => { const c = {}; arr.filter(Boolean).forEach((x) => (c[x] = (c[x] || 0) + 1)); return Object.entries(c).sort((a, b) => b[1] - a[1]).slice(0, n).map(([k, v]) => `${k} (${v})`).join('; '); };
  const pct = (n, d) => (d ? Math.round((100 * n) / d) + '%' : '');

  function summarize(role, total, rows) {
    const sal = rows.map((r) => r.salario_med_mes).filter((v) => v != null).sort((a, b) => a - b);
    const s = {
      cargo: role,
      total_vagas_glassdoor: total,
      vagas_coletadas: rows.length,
      pct_remoto: pct(rows.filter((r) => r.remoto === 'sim').length, rows.length),
      pct_com_salario: pct(sal.length, rows.length),
      salario_mediano_mes: median(sal),
      salario_p25_mes: sal.length ? sal[Math.floor(sal.length * 0.25)] : null,
      salario_p75_mes: sal.length ? sal[Math.floor(sal.length * 0.75)] : null,
      pct_candidatura_facil: pct(rows.filter((r) => r.candidatura_facil === 'sim').length, rows.length),
      top_cidades: top(rows.map((r) => r.local), 5),
      top_empresas: top(rows.map((r) => r.empresa), 5),
    };
    if (rows.some((r) => 'competencias' in r)) {
      s.top_competencias = top(rows.flatMap((r) => (r.competencias || '').split(', ')), 10);
      s.top_contratos = top(rows.flatMap((r) => (r.tipo_contrato || '').split(', ')), 4);
      s.pct_com_atribuicoes_extraidas = pct(rows.filter((r) => r.atribuicoes).length, rows.length);
    }
    return s;
  }

  function csv(rows) {
    if (!rows.length) return '';
    const cols = [...new Set(rows.flatMap((r) => Object.keys(r)))];
    const esc = (v) => { v = v == null ? '' : String(v); return /[";\n\r]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; };
    return '﻿' + [cols.join(';'), ...rows.map((r) => cols.map((c) => esc(r[c])).join(';'))].join('\r\n');
  }
  function download(name, text, type = 'text/csv;charset=utf-8') {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], { type }));
    a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  // ---------- UI ----------
  const el = document.createElement('div');
  el.id = 'gdmb-panel';
  el.innerHTML = `
  <style>
    #gdmb-panel{position:fixed;top:70px;right:16px;width:min(980px,calc(100vw - 32px));max-height:calc(100vh - 90px);overflow:auto;z-index:2147483647;background:#fff;color:#1a1a1a;border:1px solid #d0d4d9;border-radius:10px;box-shadow:0 10px 40px rgba(0,0,0,.25);font:13px/1.4 system-ui,sans-serif;padding:14px}
    #gdmb-panel h3{margin:0 0 8px;font-size:15px;display:flex;justify-content:space-between;align-items:center}
    #gdmb-panel label{display:block;font-weight:600;margin:6px 0 2px}
    #gdmb-panel textarea,#gdmb-panel input,#gdmb-panel select{width:100%;box-sizing:border-box;padding:6px;border:1px solid #c4c9cf;border-radius:6px;font:inherit}
    #gdmb-panel .row{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px}
    #gdmb-panel .chk{display:inline-flex;gap:6px;align-items:center;font-weight:400;margin-right:16px}
    #gdmb-panel .chk input{width:auto}
    #gdmb-panel button{padding:7px 12px;border-radius:6px;border:1px solid #0caa41;background:#0caa41;color:#fff;font-weight:600;cursor:pointer;margin:8px 6px 0 0}
    #gdmb-panel button.sec{background:#fff;color:#0caa41}
    #gdmb-panel button:disabled{opacity:.5;cursor:default}
    #gdmb-panel table{border-collapse:collapse;width:100%;margin-top:8px;font-size:12px}
    #gdmb-panel th,#gdmb-panel td{border:1px solid #e1e4e8;padding:4px 6px;text-align:left;vertical-align:top}
    #gdmb-panel th{background:#f4f6f8;position:sticky;top:0;cursor:pointer;white-space:nowrap}
    #gdmb-panel td.n{text-align:right;font-variant-numeric:tabular-nums}
    #gdmb-panel td details{max-width:420px;white-space:pre-wrap}
    #gdmb-panel td details summary{cursor:pointer;white-space:normal}
    #gdmb-log{color:#555;margin-top:6px;white-space:pre-wrap;font-size:12px}
  </style>
  <h3>Multi-busca de vagas · Glassdoor <button class="sec" id="gdmb-close" style="margin:0">✕</button></h3>
  <label>Cargos (um por linha)</label>
  <textarea id="gdmb-roles" rows="4">desenvolvedor python
analista de dados
engenheiro de dados
product manager</textarea>
  <div class="row">
    <div><label>Local</label><input id="gdmb-loc" value="Brasil" placeholder="Brasil, São Paulo, Recife..."></div>
    <div><label>Páginas por cargo (30 vagas/pág)</label><input id="gdmb-pages" type="number" min="1" max="30" value="2"></div>
    <div><label>Publicadas há</label><select id="gdmb-age"><option value="">Qualquer data</option><option value="1">1 dia</option><option value="3">3 dias</option><option value="7">7 dias</option><option value="14">14 dias</option><option value="30">30 dias</option></select></div>
    <div><label>Senioridade</label><select id="gdmb-sen"><option value="">Todas</option><option value="internship">Estágio</option><option value="entrylevel">Júnior/entrada</option><option value="midseniorlevel">Pleno/Sênior</option><option value="director">Diretoria</option><option value="executive">Executivo</option></select></div>
    <div><label>Contrato</label><select id="gdmb-ct"><option value="">Todos</option><option value="5QWDV">CLT</option><option value="T65DZ">PJ / Autônomo</option><option value="VDTG7">Estágio</option><option value="T9BXE">Temporário</option></select></div>
    <div><label>Ordenar</label><select id="gdmb-sort"><option value="">Relevância</option><option value="date_desc">Mais recentes</option></select></div>
  </div>
  <label class="chk"><input type="checkbox" id="gdmb-remote"> Somente remoto</label>
  <label class="chk"><input type="checkbox" id="gdmb-desc" checked> Incluir descrição e atribuições (≈0,3 s por vaga)</label>
  <div>
    <button id="gdmb-run">Buscar</button><button class="sec" id="gdmb-stop" disabled>Parar</button>
    <button class="sec" id="gdmb-csv1" disabled>CSV resumo</button><button class="sec" id="gdmb-csv2" disabled>CSV vagas</button><button class="sec" id="gdmb-json" disabled>JSON</button>
  </div>
  <div id="gdmb-log"></div>
  <div id="gdmb-sum"></div>
  <details id="gdmb-det" style="margin-top:8px"><summary style="cursor:pointer;font-weight:600">Vagas coletadas</summary><div id="gdmb-rows"></div></details>`;
  document.body.appendChild(el);

  const $ = (id) => el.querySelector('#' + id);
  const log = (t) => ($('gdmb-log').textContent = t);
  const fmt = (v) => (typeof v === 'number' ? v.toLocaleString('pt-BR') : v ?? '');
  const escH = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;');
  const LONG = new Set(['descricao', 'atribuicoes', 'requisitos', 'beneficios']);

  function cell(c, v, linkCol) {
    if (c === linkCol && v) return `<td><a href="${escH(v)}" target="_blank" rel="noopener">abrir</a></td>`;
    if (LONG.has(c) && v) { const s = String(v); return `<td><details><summary>${escH(s.slice(0, 90).replace(/\n/g, ' '))}${s.length > 90 ? '…' : ''}</summary>${escH(s)}</details></td>`; }
    return `<td class="${typeof v === 'number' ? 'n' : ''}">${escH(fmt(v))}</td>`;
  }

  function renderTable(target, rows, linkCol) {
    if (!rows.length) { target.innerHTML = '<p>Nenhum resultado.</p>'; return; }
    const cols = [...new Set(rows.flatMap((r) => Object.keys(r)))];
    let sortCol = null, asc = true;
    const draw = () => {
      const data = sortCol ? [...rows].sort((a, b) => { const x = a[sortCol], y = b[sortCol]; const r = (typeof x === 'number' && typeof y === 'number') ? x - y : String(x ?? '').localeCompare(String(y ?? ''), 'pt-BR', { numeric: true }); return asc ? r : -r; }) : rows;
      target.innerHTML = `<table><thead><tr>${cols.map((c) => `<th data-c="${c}">${c}${c === sortCol ? (asc ? ' ▲' : ' ▼') : ''}</th>`).join('')}</tr></thead><tbody>${data
        .map((r) => `<tr>${cols.map((c) => cell(c, r[c], linkCol)).join('')}</tr>`).join('')}</tbody></table>`;
      target.querySelectorAll('th').forEach((th) => (th.onclick = () => { const c = th.dataset.c; asc = sortCol === c ? !asc : true; sortCol = c; draw(); }));
    };
    draw();
  }

  let stop = false;
  $('gdmb-close').onclick = () => { stop = true; el.remove(); };
  $('gdmb-stop').onclick = () => { stop = true; log('Parando…'); };
  $('gdmb-run').onclick = async () => {
    stop = false;
    const roles = $('gdmb-roles').value.split('\n').map((s) => s.trim()).filter(Boolean);
    const pages = Math.max(1, Math.min(30, +$('gdmb-pages').value || 1));
    const withDesc = $('gdmb-desc').checked;
    const filters = [];
    if ($('gdmb-remote').checked) filters.push({ filterKey: 'remoteWorkType', values: '1' });
    if ($('gdmb-age').value) filters.push({ filterKey: 'fromAge', values: $('gdmb-age').value });
    if ($('gdmb-sen').value) filters.push({ filterKey: 'seniorityType', values: $('gdmb-sen').value });
    if ($('gdmb-ct').value) filters.push({ filterKey: 'jobTypeIndeed', values: $('gdmb-ct').value });
    if ($('gdmb-sort').value) filters.push({ filterKey: 'sortBy', values: $('gdmb-sort').value });
    $('gdmb-run').disabled = true; $('gdmb-stop').disabled = false;
    const all = [], summary = [];
    try {
      const loc = await resolveLocation($('gdmb-loc').value);
      for (const role of roles) {
        if (stop) break;
        const rows = []; let cursor = null, total = 0;
        for (let p = 1; p <= pages && !stop; p++) {
          log(`${loc.label} · "${role}" · página ${p}/${pages}…`);
          const res = await searchPage(role, loc, filters, p, cursor);
          total = res.totalJobsCount;
          (res.jobListings || []).forEach((x) => rows.push(mapJob(role, x.jobview.header, x.jobview.job)));
          cursor = res.paginationCursors?.find((c) => c.pageNumber === p + 1)?.cursor;
          if (!cursor || !res.jobListings?.length) break;
          await sleep(700);
        }
        if (withDesc) {
          let done = 0;
          await pool(rows, 3, async (r) => {
            if (stop) return;
            const d = await fetchDetail(r.listing_id);
            if (d) Object.assign(r, d);
            done++; if (done % 5 === 0 || done === rows.length) log(`${loc.label} · "${role}" · descrições ${done}/${rows.length}…`);
          });
        }
        all.push(...rows); summary.push(summarize(role, total, rows));
        renderTable($('gdmb-sum'), summary);
        await sleep(500);
      }
      window.__gdMercado = { resumo: summary, vagas: all };
      renderTable($('gdmb-rows'), all, 'link');
      log(`${stop ? 'Interrompido' : 'Concluído'}: ${summary.length} cargos · ${all.length} vagas · ${loc.label}. Salários em R$/mês, só das vagas que informam faixa. Atribuições/requisitos extraídos por cabeçalhos do texto (quando a vaga não tem seções, use a coluna descricao). Dados em window.__gdMercado.`);
      $('gdmb-csv1').disabled = $('gdmb-csv2').disabled = $('gdmb-json').disabled = false;
      $('gdmb-csv1').onclick = () => download('mercado_resumo.csv', csv(summary));
      $('gdmb-csv2').onclick = () => download('mercado_vagas.csv', csv(all));
      $('gdmb-json').onclick = () => download('mercado_vagas.json', JSON.stringify({ resumo: summary, vagas: all }, null, 2), 'application/json');
    } catch (e) { log('Erro: ' + e.message); }
    $('gdmb-run').disabled = false; $('gdmb-stop').disabled = true;
  };
})();
