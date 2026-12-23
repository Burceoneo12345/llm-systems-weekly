"""Official main-conference sources keyed by venue names from PROMPT.md."""
import json
import re
from datetime import datetime, timedelta, timezone
from html import unescape
from http.client import HTTPException
from urllib.parse import quote, urljoin


# Some conferences publish only a main program, not a separate accepted list.
LISTS = {
    "OSDI": "https://www.usenix.org/conference/osdi{yy}/technical-sessions",
    "SOSP": "https://sigops.org/s/conferences/sosp/{year}/accepted.html",
    "EuroSys": "https://{year}.eurosys.org/papers.html",
    "ASPLOS": "https://www.asplos-conference.org/asplos{year}/program/",
    "ISCA": "https://iscaconf.org/isca{year}/program/",
    "HPCA": "https://conf.researchr.org/track/hpca-{year}/hpca-{year}-main-conference",
    "MICRO": "https://www.microarch.org/micro{micro}/program/",
    "PPoPP": "https://ppopp{yy}.sigplan.org/track/PPoPP-{year}-papers",
    "NeurIPS": "https://neurips.cc/static/virtual/data/neurips-{year}-orals-posters.json",
    "ICML": "https://icml.cc/static/virtual/data/icml-{year}-orals-posters.json",
    "ACL": "https://{year}.aclweb.org/program/accepted_papers/",
}


def title_key(title):
    return re.sub(r"[\W_]+", "", title.casefold())


def _text(html):
    return " ".join(unescape(re.sub(r"<[^>]+>", "", html)).split())


def _html_titles(venue, html):
    """Return (title, individual link) pairs from the main list."""
    if venue == "OSDI":
        for link, title in re.findall(r'<h2>\s*<a href="(/conference/osdi\d+/presentation/[^"]+)">(.*?)</a>', html, re.S):
            if "/keynote" not in link:
                yield _text(title), link
    elif venue == "SOSP":
        for title in re.findall(r'<li>\s*<b>(.*?)</b>', html, re.S):
            yield _text(title), ""
    elif venue == "EuroSys":
        for link, title in re.findall(r'<td>\s*<a href="(https://dl.acm.org/doi/[^"]+)">(.*?)</a>', html, re.S):
            yield _text(title), link
    elif venue in {"ASPLOS", "ISCA", "MICRO"}:
        for panel in re.split(r'<h4 class="panel-title">', html)[1:]:
            heading = _text(panel.partition("</h4>")[0])
            if not re.match(r"Session\s+[1-9]", heading) or re.search(
                    r"\b(?:industry|industrial|workshop|posters?|tutorials?|short papers?)\b", heading, re.I):
                continue
            for title in re.findall(r'<div class="paper-title">\s*(.*?)</div>', panel, re.S):
                yield _text(title.split('<span class="ae-badges"')[0]), ""
    elif venue in {"HPCA", "PPoPP"}:
        accepted = html.partition("Accepted Papers</h3>")[2].partition("<h3")[0]
        for title in re.findall(r'<a [^>]*data-event-modal="[^"]+">(.*?)</a>\s*<div class="prog-track">Main Conference</div>', accepted, re.S):
            yield _text(title), ""
        for title in re.findall(r'<h4><a href="#[^"]+"[^>]*class="anchor-link">(.*?)</a></h4>', accepted, re.S):
            yield _text(title), ""
        if venue == "PPoPP" and not accepted:
            for table in re.findall(r'<table\b.*?</table>', html, re.S):
                if ">Main Conference</span>" in table:
                    for title in re.findall(r'>Talk</td><td[^>]*><strong[^>]*>(.*?)</strong>', table, re.S):
                        yield _text(title), ""
    elif venue == "ACL":
        for title in re.findall(r'<p><strong>(.*?)</strong><br\s*/?>\s*<em>', html, re.S):
            yield _text(title), ""


def official_list(venue, year, read, end):
    """Read one edition. Do not substitute a talk date for a publication date."""
    url = LISTS[venue].format(year=year, yy=str(year)[2:], micro=year - 1967)
    rows = []
    if venue in {"NeurIPS", "ICML"}:
        site = f"https://{venue.lower()}.cc"
        dates_url = f"{site}/Conferences/{year}/Dates"
        try:
            dates = read(dates_url).decode()
        except (OSError, HTTPException):
            dates = ""
        stamp = re.search(r"""<td title="(?:Paper )?Author Notifications?">.*?</td>\s*<td><span[^>]*>(\w+ \d+ '\d\d) \(Anywhere on Earth\)""", dates, re.S)
        notified = None
        if stamp:
            notified = datetime.strptime(stamp[1], "%b %d '%y").replace(
                hour=23, minute=59, second=59, tzinfo=timezone(-timedelta(hours=12)))
            if notified > end:
                return []
        feed = json.loads(read(url))
        if feed.get("next") or feed.get("previous") or len(feed["results"]) != feed["count"]:
            raise ValueError("官方录用名单不完整")
        forums = set()
        for event in feed["results"]:
            if (event.get("sourceurl") != f"https://openreview.net/group?id={venue}.cc/{year}/Conference"
                    or not re.fullmatch(r"Accept(?: \((?:poster|oral|spotlight|regular)\))?", event.get("decision") or "", re.I)):
                continue
            link = event["virtualsite_url"]
            if not link.startswith(f"/virtual/{year}/"):
                continue
            # Oral and poster entries may use different titles for the same paper.
            forum = event.get("paper_url")
            if forum and forum in forums:
                continue
            forums.add(forum)
            rows.append(dict(title=event["name"], url=site + link, acceptance_url=site + link,
                             decision=event["decision"], openreview=forum,
                             authors=[a["fullname"] for a in event.get("authors", [])],
                             date=notified.isoformat() if notified else None, date_source=dates_url))
    else:
        html = read(url).decode()
        heading = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
        if heading and not re.search(fr"\b{year}\b|'{str(year)[2:]}\b", _text(heading[1])):
            raise ValueError(f"官网页面届次不符 {url}")
        titles = list(_html_titles(venue, html))
        review = None
        notified = None
        if venue == "HPCA":
            stamp = re.search(r"<td>\s*Notification\s*</td>\s*<td>\s*(\w+ \d+,? \d{4})\s*</td>", html)
            if stamp:
                notified = datetime.strptime(stamp[1].replace(",", ""), "%B %d %Y").replace(
                    hour=23, minute=59, second=59, tzinfo=timezone(-timedelta(hours=12)))
                if notified > end:
                    return []
        if re.search(r"conditional on the approval", html, re.I):
            review = "官网列为有条件录用，需核实最终论文集"
            if venue == "SOSP":
                try:
                    schedule = read(urljoin(url, "schedule.html")).decode()
                except (OSError, HTTPException):
                    schedule = ""
                links = {title_key(_text(t)): link for t, link in re.findall(
                    r'<li>([^<]+?)\s*\[<a href="(https://dl.acm.org/doi/[^"]+)">paper</a>', schedule)}
                titles = [(t, links.get(title_key(t), "")) for t, _ in titles]
        if venue == "PPoPP" and not titles:
            url = f"https://ppopp{str(year)[2:]}.sigplan.org/info/ppopp-{year}-preliminary-program"
            titles = list(_html_titles(venue, read(url).decode()))
            review = "初步议程，需核实最终主会录用名单"
        if venue == "ACL":
            # The main list includes short papers. Require a match in the long-paper volume.
            volume = read(f"https://aclanthology.org/volumes/{year}.acl-long/").decode()
            long_papers = {title_key(_text(t)): "https://aclanthology.org" + path
                           for path, t in re.findall(fr'<a [^>]*href=["\x27]?(/{year}\.acl-long\.\d+/)["\x27]?>(.*?)</a>', volume, re.S)}
            titles = [(t, long_papers[title_key(t)]) for t, _ in titles if title_key(t) in long_papers]
        for title, link in titles:
            # Keep distinct keys for papers sharing a single accepted-list URL.
            page = url + "#:~:text=" + quote(title, safe="")
            paper_url = urljoin(url, link) if link else page
            row = dict(title=title, url=paper_url, acceptance_url=page if venue == "EuroSys" else paper_url, date=None)
            if notified:
                row.update(date=notified.isoformat(), date_source=url)
            if review and not link:
                row["review"] = review
            rows.append(row)
    if not rows:
        raise ValueError(f"未解析到主会论文 {url}")
    return rows
