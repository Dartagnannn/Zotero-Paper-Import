"""Discover, verify and archive scholarly PDFs. Run with Python 3.11+ and PyMuPDF."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import sys
import unicodedata
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from settings import archive_dir
DOI = re.compile(r"10\.\d{4,9}/[^\s]+", re.I)
VERSIONS = {"published": 0, "accepted": 1, "preprint": 2, "unknown": 3}
MAX_PDF = 150 * 1024 * 1024


def report(**data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def read_job(job):
    return json.loads((job / "paper.json").read_text(encoding="utf-8"))


def write_job(job, data):
    job.mkdir(parents=True, exist_ok=True)
    target = job / "paper.json"
    part = job / f".paper-{uuid4().hex}.tmp"
    try:
        part.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)


def digest(path):
    with Path(path).open("rb") as f:
        import hashlib
        return hashlib.file_digest(f, "sha256").hexdigest()


def canonical(x):
    return "".join(c for c in unicodedata.normalize("NFKC", x or "").casefold() if c.isalnum())


def surname_tokens(authors):
    names = []
    for a in authors:
        name = a.get("lastName") or a.get("name") or ""
        if not a.get("lastName"):
            name = name.split(",", 1)[0] if "," in name else (name.split() or [""])[-1]
        names.append(canonical(name))
    return {name for name in names if len(name) >= 2}


def plain(x):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", str(x or ""))).split())


def doi_value(x):
    x = unquote(str(x or "").strip().strip("<>"))
    if x.lower().startswith(("https://doi.org/", "http://doi.org/", "https://dx.doi.org/")):
        x = urlsplit(x).path.lstrip("/")
    x = re.sub(r"^doi:\s*", "", x, flags=re.I).strip()
    return x.lower().rstrip(".,;") if DOI.fullmatch(x) else ""


def get(url, accept=None, timeout=12):
    return urlopen(Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; Codex Zotero Paper Import/1.0)",
        "Accept": accept or "application/json",
    }), timeout=timeout)


def get_json(url, params=None, accept=None):
    if params:
        url += "?" + urlencode(params)
    with get(url, accept) as response:
        return json.loads(response.read(7_000_000))


def candidate(url, source, version="unknown"):
    if not isinstance(url, str):
        return None
    url = re.sub(r"^http://", "https://", unescape(url.strip()), flags=re.I)
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password:
        return None
    if preprint_host(p.hostname) or arxiv_id(doi_value(url)):
        version = "preprint"
    return {"url": url, "source": source, "version": version if version in VERSIONS else "unknown"}


def preprint_host(host):
    return any(host == h or host.endswith("." + h) for h in ("arxiv.org", "biorxiv.org", "medrxiv.org"))


def arxiv_id(d):
    return d.removeprefix("10.48550/arxiv.") if d.startswith("10.48550/arxiv.") else ""


def arxiv_ref(query):
    """Normalize an arXiv URL or ID without mistaking another site's URL for one."""
    url = urlsplit(query)
    if url.scheme in ("http", "https") and url.hostname in ("arxiv.org", "www.arxiv.org", "export.arxiv.org"):
        match = re.fullmatch(r"/(?:abs|pdf|html)/(.+?)(?:\.pdf)?/?", unquote(url.path), re.I)
        query = match[1] if match else ""
    match = re.fullmatch(r"(?:arxiv:\s*)?(\d{4}\.\d{4,5}|[a-z][\w.-]*/\d{7})(v\d+)?", query, re.I)
    return match[1].lower() + (match[2] or "").lower() if match else ""


def record(title, doi="", authors=None, year="", kind="journalArticle", info=None, urls=()):
    return {
        "title": plain(title), "doi": doi_value(doi), "authors": authors or [],
        "year": str(year or ""), "kind": kind, "info": {k: plain(v) for k, v in (info or {}).items() if v},
        "candidates": [u for u in urls if u],
    }


def authors_crossref(data):
    return [{"firstName": x.get("given", ""), "lastName": x["family"]}
            if x.get("family") else {"name": x["name"]}
            for x in data or [] if x.get("family") or x.get("name")]


def crossref(d, title):
    base = "https://api.crossref.org/works"
    if d:
        rows = [get_json(base + "/" + quote(d, safe=""))["message"]]
    else:
        rows = get_json(base, {"query.title": title, "rows": 7})["message"]["items"]
    out = []
    for x in rows:
        t = (x.get("title") or [""])[0]
        sub = (x.get("subtitle") or [""])[0]
        if sub and not canonical(t).endswith(canonical(sub)):
            t = t.rstrip(": ") + ": " + sub
        kind = {"proceedings-article":"conferencePaper", "posted-content":"preprint",
                "book-chapter":"bookSection", "book":"book", "dissertation":"thesis"}.get(x.get("type"), "journalArticle")
        version = "preprint" if kind == "preprint" else "published"
        date = ((x.get("published") or x.get("issued") or {}).get("date-parts") or [[]])[0]
        row = record(t, x.get("DOI"), authors_crossref(x.get("author")),
            date[0] if date else "", kind, {
                "date": "-".join(str(v).zfill(2 if i else 4) for i, v in enumerate(date) if v),
                "venue": (x.get("container-title") or [""])[0], "abstractNote": x.get("abstract"),
                "volume": x.get("volume"), "issue": x.get("issue"), "pages": x.get("page") or x.get("article-number"),
                "ISSN": (x.get("ISSN") or [""])[0], "publisher": x.get("publisher"),
            }, [candidate(x.get("URL"), "DOI / 出版页", version)] +
                [candidate(y.get("URL"), "Crossref 登记链接", version) for y in x.get("link", [])
                 if "pdf" in (y.get("content-type","") + y.get("URL","")).lower()])
        row["published_dois"] = [y.get("id") for y in (x.get("relation") or {}).get("is-preprint-of", [])
                                 if str(y.get("id-type", "")).lower() == "doi"]
        out.append(row)
    return out


def datacite(d, title):
    base = "https://api.datacite.org/dois"
    safe_title = title.replace("\\", " ").replace('"', " ")
    data = (get_json(base + "/" + quote(d, safe="")) if d else
            get_json(base, {"query": f'titles.title:"{safe_title}"', "page[size]": 7,
                            "resource-type-id": "text"})).get("data")
    items = data if isinstance(data, list) else [data]
    out = []
    for row in filter(None, items):
        x = row["attributes"]
        types = x.get("types") or {}
        ids = x.get("doi") or row.get("id")
        k = (types.get("resourceType") or "") + " " + (types.get("resourceTypeGeneral") or "")
        if not re.search("text|article|preprint|paper|thesis|dissertation|report|publication|chapter", k, re.I):
            continue
        pre = bool(arxiv_id(doi_value(ids)) or "preprint" in k.lower())
        kind = "preprint" if pre else ("thesis" if re.search("thesis|dissertation", k, re.I) else "journalArticle")
        a = [{"firstName": y.get("givenName", ""), "lastName": y["familyName"]}
             if y.get("familyName") else {"name": y["name"]}
             for y in x.get("creators", []) if y.get("familyName") or y.get("name")]
        row = record((x.get("titles") or [{}])[0].get("title"), ids, a, x.get("publicationYear"), kind, {
            "venue": x.get("publisher"),
            "abstractNote": next((y.get("description") for y in x.get("descriptions", []) if y.get("descriptionType")=="Abstract"), ""),
        }, [candidate(x.get("url"), "DataCite / 仓储", "preprint" if pre else "unknown")])
        row["published_dois"] = [y.get("relatedIdentifier") for y in x.get("relatedIdentifiers") or []
                                 if y.get("relationType") == "IsPreprintOf" and y.get("relatedIdentifierType") == "DOI"]
        out.append(row)
    return out


def europepmc(d, title):
    search = "DOI:" + d if d else 'TITLE:"' + title.replace('"', " ") + '"'
    data = get_json("https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                    {"query": search, "resultType": "core", "format": "json", "pageSize": 8})
    out = []
    for x in data.get("resultList", {}).get("result", []):
        pmcid = x.get("pmcid")
        links = [candidate(y.get("url"), "Europe PMC 全文链接", "unknown")
                 for y in (x.get("fullTextUrlList") or {}).get("fullTextUrl", [])
                 if y.get("documentStyle", "").lower() == "pdf" or y.get("availabilityCode") in ("OA", "F")]
        if pmcid:
            links.extend([candidate(f"https://europepmc.org/articles/{pmcid}?pdf=render", "Europe PMC", "unknown"),
                          candidate(f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/", "PubMed Central", "unknown")])
        a = [{"firstName": y.get("firstName", ""), "lastName": y["lastName"]}
             if y.get("lastName") else {"name": y["fullName"]}
             for y in (x.get("authorList") or {}).get("author", []) if y.get("lastName") or y.get("fullName")]
        j = x.get("journalInfo") or {}
        out.append(record(x.get("title"), x.get("doi"), a, x.get("pubYear"),
                          "preprint" if x.get("source") == "PPR" else "journalArticle", {
                              "venue": (j.get("journal") or {}).get("title"),
                              "date": x.get("firstPublicationDate"), "abstractNote": x.get("abstractText"),
                              "volume": j.get("volume"), "issue": j.get("issue"), "pages": x.get("pageInfo"),
                              "pmcid": pmcid,
                          }, links))
    return out


def openalex(d, title):
    base = "https://api.openalex.org/works"
    params = {}
    if os.getenv("OPENALEX_API_KEY"):
        params["api_key"] = os.environ["OPENALEX_API_KEY"]
    if d:
        rows = [get_json(base + "/https://doi.org/" + quote(d, safe="/"), params)]
    else:
        rows = get_json(base, {**params, "search": title, "per-page": 7}).get("results", [])
    out = []
    vmap = {"publishedVersion":"published", "acceptedVersion":"accepted", "submittedVersion":"preprint"}
    for x in rows:
        links = []
        for loc in [x.get("best_oa_location"), x.get("primary_location"), *(x.get("locations") or [])]:
            if not loc:
                continue
            for key in ("pdf_url", "landing_page_url"):
                if key == "pdf_url" or loc.get("is_oa"):
                    links.append(candidate(loc.get(key), "OpenAlex 全文位置", vmap.get(loc.get("version"), "unknown")))
        names = [(y.get("author") or {}).get("display_name") for y in x.get("authorships", [])]
        j = (x.get("primary_location") or {}).get("source") or {}
        out.append(record(x.get("title"), x.get("doi"),
            [{"name": n} for n in names if n], x.get("publication_year"),
            "preprint" if x.get("type") == "preprint" else "journalArticle",
            {"date": x.get("publication_date"), "venue": j.get("display_name")}, links))
    return out


def unpaywall(d, _title):
    if not (d and os.getenv("UNPAYWALL_EMAIL")):
        return []
    x = get_json("https://api.unpaywall.org/v2/" + quote(d, safe="/"), {"email": os.environ["UNPAYWALL_EMAIL"]})
    vmap = {"publishedVersion":"published", "acceptedVersion":"accepted", "submittedVersion":"preprint"}
    links = [candidate(y.get(k), "Unpaywall 开放获取", vmap.get(y.get("version"), "unknown"))
             for y in x.get("oa_locations", []) for k in ("url_for_pdf", "url_for_landing_page")]
    return [record(x.get("title"), d, year=x.get("year"), urls=links)]


def semantic(d, _title):
    if not d:
        return []
    x = get_json("https://api.semanticscholar.org/graph/v1/paper/DOI:" + quote(d, safe="/"),
                 {"fields":"title,externalIds,openAccessPdf,year,authors,venue"})
    ext = x.get("externalIds") or {}
    links = [candidate((x.get("openAccessPdf") or {}).get("url"), "Semantic Scholar 开放获取")]
    if ext.get("ArXiv"):
        links.append(candidate("https://arxiv.org/pdf/" + ext["ArXiv"], "arXiv", "preprint"))
    return [record(x.get("title"), ext.get("DOI"), [{"name": a["name"]} for a in x.get("authors", []) if a.get("name")],
                   x.get("year"), info={"venue": x.get("venue")}, urls=links)]


def dedup_urls(items):
    unique = {}
    for x in filter(None, items):
        k = x["url"].split("#")[0]
        if k not in unique or VERSIONS[x["version"]] < VERSIONS[unique[k]["version"]]:
            unique[k] = x
    return list(unique.values())


def publication_hits(seed, linked_dois, rows):
    """Prefer an explicit preprint-to-publication link, then exact title and authors."""
    formal = [x for x in rows if x["doi"] and x["doi"] != seed["doi"] and
              not arxiv_id(x["doi"]) and x["kind"] in ("journalArticle", "conferencePaper") and x["info"].get("venue")]
    if linked_dois:
        return [x for x in formal if x["doi"] in linked_dois]
    names = surname_tokens(seed["authors"])
    return [x for x in formal if names and names == surname_tokens(x["authors"])
            and canonical(x["title"]) == canonical(seed["title"])]


def discover(args):
    query = args.query.strip()
    proceedings = getattr(args, "proceedings_url", None)
    if proceedings:
        if (getattr(args, "keep_preprint", False) or not candidate(proceedings, "正式会议论文集")
                or not getattr(args, "proceedings_venue", None) or not getattr(args, "proceedings_year", None)):
            raise ValueError("无 DOI 的正式会议版须提供经核对的 HTTPS 出版页、会议名和发表年份；不能与 --keep-preprint 同用。")
    elif any(getattr(args, f"proceedings_{key}", None) for key in ("venue", "year", "title")):
        raise ValueError("会议版参数须和 --proceedings-url 同用。")
    d = doi_value(query)
    arxiv = arxiv_ref(arxiv_id(d) or query)
    revision = arxiv if getattr(args, "keep_preprint", False) else ""
    if arxiv:
        arxiv = re.sub(r"v\d+$", "", arxiv, flags=re.I)
        d = "10.48550/arxiv." + arxiv
    landing = query if urlsplit(query).scheme in ("http", "https") and not d else ""
    if landing:
        with get(landing, "text/html,application/xhtml+xml") as response:
            p = page_info(response.read(2_000_000))
        query = p.meta.get("citation_title") or p.meta.get("og:title") or ""
        d = doi_value(p.meta.get("citation_doi"))
        if not (d or query):
            raise ValueError("出版页未提供题名或 DOI；请用题名、DOI，或查阅页面后再试。")
    sources = [crossref, datacite, europepmc, openalex] + ([semantic, unpaywall] if d else [])

    def find(fn, doi=d, title=query):
        try:
            return fn(doi, title), "ok"
        except HTTPError as e:
            return [], f"HTTP {e.code}"
        except Exception as e:
            return [], type(e).__name__

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(find, sources))
    checked = {fn.__name__: state for fn, (rows,state) in zip(sources, results)
               if fn != unpaywall or os.getenv("UNPAYWALL_EMAIL")}
    rows = [x for rows,_ in results for x in rows if x["title"]]
    accepted = [x for x in rows if (x["doi"] == d if d else canonical(x["title"]) == canonical(query))]
    preprint = next((x for x in accepted if x["kind"] == "preprint" or arxiv_id(x["doi"])), None) if d else None
    if preprint and not proceedings and not getattr(args, "keep_preprint", False):
        linked_dois = {doi_value(value) for x in accepted for value in x.get("published_dois", [])}
        linked_dois.discard("")
        requests = [(fn, formal_doi, preprint["title"]) for formal_doi in sorted(linked_dois)[:5]
                    for fn in (crossref, europepmc)]
        if not requests:
            requests = [(fn, "", preprint["title"]) for fn in (crossref, europepmc)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            publications = list(pool.map(lambda req: find(*req), requests))
        for (fn, lookup, _), (_, state) in zip(requests, publications):
            checked[f"{fn.__name__}:publication:{lookup or 'title'}"] = state
        comparison = publication_hits(preprint, linked_dois, [x for batch, _ in publications for x in batch])
        if len({x["doi"] for x in comparison}) > 1:
            choices = {x["doi"]: {k:x[k] for k in ("title","doi","year","authors","kind")} for x in comparison}
            report(status="needs_identification", query=args.query, sources=checked, candidates=list(choices.values())[:5])
            return
        if comparison:
            official_doi = comparison[0]["doi"]
            with ThreadPoolExecutor(max_workers=4) as pool:
                extra_sources = [openalex, semantic, unpaywall]
                extra = list(pool.map(lambda fn: find(fn, official_doi, comparison[0]["title"]), extra_sources))
            rows.extend([*comparison, *(x for batch, _ in extra for x in batch if x["doi"] == official_doi)])
            for fn, (_, state) in zip(extra_sources, extra):
                if fn != unpaywall or os.getenv("UNPAYWALL_EMAIL"):
                    checked[f"{fn.__name__}:publication:{official_doi}"] = state
            accepted = comparison
    if not d and len({x["doi"] for x in accepted if x["doi"]}) > 1:
        formal = [x for x in accepted if x["doi"] and x["kind"] != "preprint" and not arxiv_id(x["doi"])]
        if len({x["doi"] for x in formal}) == 1:
            formal_doi = formal[0]["doi"]
            preprints = [x for x in accepted if x["kind"] == "preprint" or arxiv_id(x["doi"])]
            if all(publication_hits(x, {doi_value(v) for v in x.get("published_dois", []) if doi_value(v)}, formal)
                   for x in preprints if x["authors"] or x.get("published_dois")):
                if not preprints or any(x["authors"] or x.get("published_dois") for x in preprints):
                    preprint = next((x for x in preprints if x["authors"]), None)
                    accepted = [x for x in formal if x["doi"] == formal_doi]
        else:
            # Institutional repository copies can have separate DataCite DOIs.
            # Prefer a unique journal record only if the alternatives are
            # identified repository versions with overlapping authors.
            indexed = {x["doi"] for (batch,_),fn in zip(results,sources)
                       if fn in (crossref,europepmc) for x in batch
                       if x in formal and x["info"].get("venue")}
            if len(indexed) == 1:
                official = next(iter(indexed))
                base = next(x for x in formal if x["doi"] == official)
                copies = {x["doi"] for (batch,_),fn in zip(results,sources)
                          if fn == datacite for x in batch if x in formal
                          and (surname_tokens(x["authors"]) & surname_tokens(base["authors"]))
                          and any(re.search(r"repository|eprints|openaccess|ora\.|spiral\.|dspace", u["url"], re.I)
                                  for u in x["candidates"])}
                if {x["doi"] for x in formal} <= copies | indexed:
                    accepted = [x for x in formal if x["doi"] == official]
    if not accepted or (not d and len({x["doi"] for x in accepted if x["doi"]}) > 1):
        ranked = sorted(rows, key=lambda x: -SequenceMatcher(None, canonical(query), canonical(x["title"])).ratio())
        choices = {}
        for x in accepted or ranked:
            choices.setdefault(x["doi"] or canonical(x["title"]),
                               {k:x[k] for k in ("title","doi","year","authors","kind")})
        report(status="needs_identification", query=args.query, sources=checked, candidates=list(choices.values())[:5])
        return
    chosen = next((x for x in accepted if x["doi"]), accepted[0])
    matched = [x for x in rows if
               (x["doi"] == chosen["doi"] and chosen["doi"]) or
               (not x["doi"] and canonical(x["title"]) == canonical(chosen["title"]))]
    links = chosen["candidates"] + [u for x in matched for u in x["candidates"]]
    if preprint and preprint["doi"] != chosen["doi"]:
        chosen["related_preprint"] = {k:preprint[k] for k in ("title", "doi", "authors", "year")}
        if canonical(preprint["title"]) == canonical(chosen["title"]):
            links += [candidate(u["url"], u["source"], "preprint")
                      for x in rows if x["doi"] == preprint["doi"] for u in x["candidates"]]
            if arxiv:
                links.append(candidate("https://arxiv.org/pdf/" + arxiv, "arXiv", "preprint"))
    if chosen["doi"]:
        a = arxiv_id(chosen["doi"])
        if a:
            chosen["kind"] = "preprint"
        links.append(candidate("https://doi.org/" + quote(chosen["doi"], safe="/"), "DOI / 出版页",
                               "preprint" if chosen["kind"] == "preprint" else "published"))
        if a and not revision:
            links.insert(0, candidate("https://arxiv.org/pdf/" + a, "arXiv", "preprint"))
        elif revision:
            links = [candidate("https://arxiv.org/pdf/" + revision, "arXiv", "preprint")]
    if landing:
        links.insert(0, candidate(landing, "用户提供的出版页"))
    for x in matched:
        chosen["authors"] = chosen["authors"] or x["authors"]
        chosen["year"] = chosen["year"] or x["year"]
        for k,v in x["info"].items():
            chosen["info"].setdefault(k, v)
    if proceedings:
        if chosen["kind"] != "preprint" and not arxiv_id(chosen["doi"]):
            raise ValueError("--proceedings-url 以已核对为同一论文的预印本为输入；有正式 DOI 时直接使用 DOI。")
        source = chosen
        page = candidate(proceedings, "已核对的正式会议论文集", "published")
        if page["version"] != "published":
            raise ValueError("会议出版页不能是预印本仓储。")
        chosen = record(args.proceedings_title or source["title"], authors=source["authors"],
                        year=args.proceedings_year, kind="conferencePaper",
                        info={"venue": args.proceedings_venue, "publicationUrl": page["url"]})
        chosen["related_preprint"] = {k:source[k] for k in ("title", "doi", "authors", "year")}
        links = [page]
    chosen["candidates"] = dedup_urls(links)
    chosen["checked"] = checked
    chosen["query"] = args.query
    if (args.job / "paper.json").exists():
        old = read_job(args.job)
        if (old["doi"], canonical(old["title"])) != (chosen["doi"], canonical(chosen["title"])):
            raise ValueError("工作目录已有另一篇论文；请为本篇创建独立的 --job。")
        for k in ("pdf", "archive", "zotero", "title_zh"):
            if k in old:
                chosen[k] = old[k]
    write_job(args.job, chosen)
    report(status="identified", job=str(args.job), **chosen)


class PublicationPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.pdfs = []
        self.href = ""
        self.label = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            value = a.get("content") or ""
            if key and value:
                self.meta.setdefault(key, value)
            if key in ("citation_pdf_url", "eprints.document_url", "bepress_citation_pdf_url"):
                self.pdfs.append(value)
        if tag in ("a", "link"):
            href = a.get("href") or ""
            if ("application/pdf" in (a.get("type") or "") or
                re.search(r"\bpdf\b", (a.get("title") or "") + " " + (a.get("aria-label") or ""))):
                self.pdfs.append(href)
            if tag == "a":
                self.href, self.label = href, ""

    def handle_data(self, data):
        if self.href:
            self.label += data

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            if re.search(r"\b(?:download\s+(?:the\s+)?pdf|full.text\s+pdf|pdf)\b", self.label, re.I):
                self.pdfs.append(self.href)
            self.href = ""


def page_info(data):
    p = PublicationPage()
    p.feed(data.decode("utf-8", "replace"))
    return p


def verify_pdf(path, paper, manual=False, version="unknown"):
    import pymupdf

    with Path(path).open("rb") as f:
        if b"%PDF-" not in f.read(1024):
            raise ValueError("内容不是 PDF")
    with pymupdf.open(path, filetype="pdf") as doc:
        if not doc.is_pdf or not len(doc) or doc.needs_pass or doc.is_repaired:
            raise ValueError("PDF 损坏、需要密码或没有页面")
        mt = (doc.metadata or {}).get("title", "")
        pages = [doc[i].get_text(sort=True) for i in range(min(len(doc), 3))]
        first = [line.strip() for p in pages[:1] for line in p.splitlines() if line.strip()]
        short = "\n".join(first[:12])
        header = "\n".join(first[:70])
        if re.search(r"(?im)^\s*(?:online\s+)?supplement(?:ary|al)(?:\s+(?:data|information|materials?|appendix|figures?|tables?))?(?:\s*[:.]?\s*$|\s+(?:for|to|accompanying)\b)", f"{mt}\n{short}"):
            raise ValueError("看起来是补充材料")
        if re.search(r"(?im)^\s*(?:author |publisher )?correction(?:\s+to)?\s*[:.]|^\s*(?:publisher's note|erratum|corrigendum)\s*:", f"{mt}\n{short}"):
            if not re.search(r"correction|erratum|corrigendum", paper["title"], re.I):
                raise ValueError("看起来是勘误或更正")
        title = canonical(paper["title"])
        doi = paper["doi"]
        in_title = len(title) >= 10 and any(title in canonical(x) for x in (header, mt, "\n".join(pages[:2])))
        in_doi = bool(doi and re.search(re.escape(doi) + r"(?![\w/-])", header.casefold()))
        if (re.search(r"(?im)^\s*arxiv:\d|\bthis version posted\b|\bnot certified by peer review\b", header)
                or "biorxiv" in canonical(mt)[:12] or "medrxiv" in canonical(mt)[:12]):
            version = "preprint"
        elif re.search(r"(?im)^\s*(?:accepted manuscript|author manuscript|author accepted manuscript|journal pre-proof)\s*$", header):
            version = "accepted"
        explicit = re.findall(r"(?i)(?:doi\s*:\s*|(?:dx\.)?doi\.org/\s*)(10\.\d{4,9}/\S+)", header)
        explicit = [doi_value(x.rstrip(".,;:)]}")) for x in explicit]
        explicit = [x for x in explicit if x]
        if doi and explicit and doi not in explicit and version != "preprint" and not manual:
            raise ValueError(f"PDF 首页列出的 DOI 与目标不同（{explicit[0]}）")
        if doi and not in_doi and version == "preprint" and not manual:
            last_names = surname_tokens(paper["authors"])
            if last_names and not any(name in canonical(header) for name in last_names):
                raise ValueError("预印本的首页作者与题录无法互证")
        if not (in_title or in_doi or manual):
            raise ValueError("PDF 首页未能匹配题名或 DOI")
        if not manual and len(canonical("".join(pages))) < 200:
            raise ValueError("PDF 正文无法提取；需要人工判断")
        if re.search(r"(?im)^\s*(?:abstract only|extended abstract only|table of contents)\s*$", short):
            raise ValueError("只包含摘要或目录")
        return {"pages": len(doc), "identity": "title" if in_title else "doi" if in_doi else "manual", "version": version}


def grab(job, paper, entry):
    errors = []
    best = None
    queue = [(entry["url"], 0)]
    seen = set()
    while queue and len(seen) < 4:
        url, depth = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        tmp = None
        try:
            with get(url, "application/pdf,text/html;q=0.9,*/*;q=0.5") as response:
                goal = response.geturl()
                start = response.read(8192)
                if b"%PDF-" in start[:1024]:
                    tmp = job / f"candidate-{uuid4().hex}.pdf"
                    n = len(start)
                    with tmp.open("xb") as f:
                        f.write(start)
                        while block := response.read(512 * 1024):
                            n += len(block)
                            if n > MAX_PDF:
                                raise ValueError("PDF 超过 150 MiB")
                            f.write(block)
                    h = response.headers.get("Content-Length")
                    if h and int(h) != n:
                        raise ValueError("响应内容未完整下载")
                    v = entry["version"]
                    host = urlsplit(goal).hostname or ""
                    if preprint_host(host):
                        v = "preprint"
                    check = verify_pdf(tmp, paper, version=v)
                    best = (tmp, {**entry, **check, "url": goal})
                    break
                if depth < 1 and ("html" in response.headers.get("Content-Type", "") or b"<html" in start.lower()):
                    p = page_info(start + response.read(2_000_000))
                    new = [candidate(urljoin(goal, ref), entry["source"]) for ref in p.pdfs if ref]
                    queue.extend((x["url"], depth+1) for x in dedup_urls(new)[:3])
                errors.append("网页或无全文")
        except HTTPError as e:
            errors.append(f"HTTP {e.code}")
        except (OSError, ValueError, RuntimeError) as e:
            errors.append(str(e)[:160])
        finally:
            if tmp and not best:
                tmp.unlink(missing_ok=True)
    return best, {"source": entry["source"], "host": urlsplit(entry["url"]).hostname,
                  "outcome": "verified" if best else "; ".join(dict.fromkeys(errors)) or "不可读"}


def fetch(args):
    job, paper = args.job, read_job(args.job)
    attempts = []
    if args.file:
        check = verify_pdf(args.file, paper, args.verified_manually, args.version)
        chosen = (args.file, {"url": args.source_url or "", "source": "本地已有或浏览器下载的 PDF", **check})
    else:
        if args.verified_manually:
            raise ValueError("--verified-manually 仅用于已人工核对的 --file。")
        if args.url and not candidate(args.url, "补查来源", args.version):
            raise ValueError("请提供 HTTPS 全文或出版页 URL。")
        links = ([candidate(args.url, "补查来源", args.version)] if args.url else paper["candidates"])
        links = sorted(links, key=lambda x: VERSIONS[x["version"]])[:24]
        chosen = None
        with ThreadPoolExecutor(max_workers=4) as pool:
            for i in range(0, len(links), 4):
                batch = list(pool.map(lambda x: grab(job, paper, x), links[i:i+4]))
                for new, attempt in batch:
                    attempts.append(attempt)
                    if new and (not chosen or VERSIONS[new[1]["version"]] < VERSIONS[chosen[1]["version"]]):
                        if chosen:
                            chosen[0].unlink(missing_ok=True)
                        chosen = new
                    elif new:
                        new[0].unlink(missing_ok=True)
                if chosen and chosen[1]["version"] == "published":
                    break
    if not chosen:
        report(status="no_verified_pdf", attempts=attempts, existing=paper.get("pdf"))
        return
    path, details = chosen
    current = paper.get("pdf") or {}
    if (current and Path(current.get("path","")).is_file() and
        VERSIONS[current["version"]] < VERSIONS[details["version"]]):
        if not args.file:
            path.unlink(missing_ok=True)
        report(status="better_version_already_staged", pdf=current, attempts=attempts)
        return
    sha = digest(path)
    staged = job / f"verified-{sha[:16]}.pdf"
    if not staged.exists():
        if args.file:
            shutil.copyfile(path, staged)
            if digest(staged) != sha:
                staged.unlink(missing_ok=True)
                raise ValueError("复制期间源文件发生变化")
        else:
            path.replace(staged)
    elif digest(staged) != sha:
        raise ValueError("工作目录已有内容冲突的文件")
    if not args.file:
        path.unlink(missing_ok=True)
    paper["pdf"] = {**details, "path": str(staged), "sha256": sha}
    if (paper.get("archive") or {}).get("sha256") != sha:
        paper.pop("archive", None)
    write_job(job, paper)
    report(status="verified", pdf=paper["pdf"], attempts=attempts)


def filename_stem(s):
    s = " ".join(unicodedata.normalize("NFC", s).split()).strip().rstrip(".")
    s = s.translate(str.maketrans('<>:"/\\|?*', '＜＞：＂／＼｜？＊'))
    s = re.sub(r"[\x00-\x1f]", "", s)
    if re.match(r"(?i)^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)", s):
        s = "_" + s
    return s


def shorten(s, n):
    if len(s.encode("utf-16-le")) <= n * 2:
        return s
    return s.encode("utf-16-le")[:(n-1)*2].decode("utf-16-le", "ignore").rstrip(" .") + "…"


def archive(args):
    archive_path = archive_dir()
    paper = read_job(args.job)
    title_zh = " ".join((args.title_zh or paper.get("title_zh") or "").split())
    pdf = paper.get("pdf")
    if not pdf:
        raise ValueError("请先核验并下载 PDF")
    src = Path(pdf["path"])
    if not src.is_file() or digest(src) != pdf["sha256"]:
        raise ValueError("已验证 PDF 缺失或内容已变；重新执行 fetch。")
    archive_path.mkdir(parents=True, exist_ok=True)
    if args.reuse:
        old = args.reuse.resolve()
        if old.parent != archive_path.resolve() or not old.is_file() or digest(old) != pdf["sha256"]:
            raise ValueError("--reuse 必须是真实存档目录内与已核验 PDF 完全相同的文件")
        target = old
    else:
        primary = filename_stem(title_zh)
        original = filename_stem(paper["title"])
        if not primary:
            raise ValueError("请用 --title-zh 提供中文题名")
        base = (shorten(primary, 68) + " (" + shorten(original, 120) + ")") if canonical(primary) != canonical(original) else shorten(original, 183)
        target = archive_path / (base + ".pdf")
        if target.exists() and digest(target) != pdf["sha256"]:
            target = archive_path / (base + " [" + pdf["sha256"][:10] + "].pdf")
        if not target.exists():
            tmp = archive_path / f".archive-{uuid4().hex}.tmp"
            try:
                shutil.copyfile(src, tmp)
                if digest(tmp) != pdf["sha256"]:
                    raise ValueError("存档复制后哈希不匹配")
                try:
                    os.link(tmp, target)
                except FileExistsError:
                    pass
            finally:
                tmp.unlink(missing_ok=True)
        if digest(target) != pdf["sha256"]:
            raise ValueError("存档路径已有不同文件，未覆盖")
    paper["archive"] = {"path": str(target), "sha256": pdf["sha256"]}
    if title_zh:
        paper["title_zh"] = title_zh
    write_job(args.job, paper)
    report(status="archived", **paper["archive"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func in (("discover",discover), ("fetch",fetch), ("archive",archive)):
        p = sub.add_parser(name)
        p.set_defaults(func=func)
        p.add_argument("--job", required=True, type=lambda x: Path(x).resolve())
        if name == "discover":
            p.add_argument("query")
            p.add_argument("--keep-preprint", action="store_true",
                           help="仅在明确要求使用预印本时保留输入版本；arXiv ID 可带 vN")
            p.add_argument("--proceedings-url", help="已人工核对的无 DOI 正式会议论文集页")
            p.add_argument("--proceedings-venue")
            p.add_argument("--proceedings-year")
            p.add_argument("--proceedings-title", help="正式题名与预印本不同才填写")
        if name == "fetch":
            choice = p.add_mutually_exclusive_group()
            choice.add_argument("--url")
            choice.add_argument("--file", type=lambda x: Path(x).resolve())
            p.add_argument("--source-url")
            p.add_argument("--version", choices=VERSIONS, default="unknown")
            p.add_argument("--verified-manually", action="store_true")
        if name == "archive":
            p.add_argument("--title-zh")
            p.add_argument("--reuse", type=Path)
    args = parser.parse_args()
    try:
        args.func(args)
    except Exception as e:
        report(status="error", error=str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
