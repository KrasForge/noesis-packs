"""Open positions from the public feeds of applicant tracking systems, one row for each.

CAREER_BOARDS names the boards, separated by spaces: ``greenhouse:acme lever:globex rss:https://example.org/jobs.xml``.
It is a variable and not a setting of the pack because which employers somebody follows is private.

    greenhouse lever ashby workable recruitee smartrecruiters softgarden join    the name in the address of the board
    personio        the name, or name.jobs.personio.com for a board that is not on .de
    hn              whoishiring: the newest "Who is hiring?" thread
    rss             the address of a feed
    page            the address of one posting that describes itself as a JobPosting (JSON-LD)

Boards for Germany. They take words to search for and, after an @, a place; "+" stands for a space:

    arbeitsagentur  Softwareentwickler@Berlin or IT-Sicherheit@Bad+Homburg~50 (within 50 km): the Federal Employment Agency
    arbeitnow       rust@Berlin: the newest positions of arbeitnow.com
    germantechjobs  security@München: IT positions that all state a salary
    bund            Informatik: positions of the federal, state and local authorities (service.bund.de)
    berlinstartupjobs    engineering, or another category in the address of the site

Nothing is guessed: what a feed does not say is empty. A board that cannot be read gives one row that says so and has
no title, and the refinery sets that row aside. If no board can be read, nothing is published.
"""

import base64
import csv
import html
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import quote, unquote_plus

COLUMNS = ["vacancy_id", "ats", "board", "employer", "title", "department", "employment_type", "work_mode", "city",
           "country", "locations", "salary_min", "salary_max", "currency", "salary_period", "sponsorship", "languages",
           "published_on", "apply_url", "description", "problem"]
LARGEST = 60_000_000
COUNTRIES = {
    "austria": "AT", "österreich": "AT", "belgium": "BE", "bulgaria": "BG", "croatia": "HR", "cyprus": "CY",
    "czechia": "CZ", "czech republic": "CZ", "denmark": "DK", "estonia": "EE", "finland": "FI", "france": "FR",
    "germany": "DE", "deutschland": "DE", "greece": "GR", "hungary": "HU", "ireland": "IE", "italy": "IT",
    "latvia": "LV", "lithuania": "LT", "luxembourg": "LU", "malta": "MT", "netherlands": "NL", "the netherlands": "NL",
    "poland": "PL", "portugal": "PT", "romania": "RO", "slovakia": "SK", "slovenia": "SI", "spain": "ES",
    "sweden": "SE", "norway": "NO", "iceland": "IS", "liechtenstein": "LI", "switzerland": "CH", "schweiz": "CH",
    "united kingdom": "GB", "uk": "GB", "great britain": "GB", "england": "GB", "scotland": "GB", "ukraine": "UA",
    "serbia": "RS", "turkey": "TR", "türkiye": "TR", "united states": "US", "united states of america": "US",
    "usa": "US", "canada": "CA", "mexico": "MX", "brazil": "BR", "argentina": "AR", "colombia": "CO", "chile": "CL",
    "israel": "IL", "united arab emirates": "AE", "uae": "AE", "saudi arabia": "SA", "egypt": "EG",
    "south africa": "ZA", "kenya": "KE", "nigeria": "NG", "india": "IN", "singapore": "SG", "japan": "JP",
    "south korea": "KR", "korea": "KR", "china": "CN", "hong kong": "HK", "taiwan": "TW", "australia": "AU",
    "new zealand": "NZ", "philippines": "PH", "indonesia": "ID", "malaysia": "MY", "thailand": "TH", "vietnam": "VN",
}
LANGUAGES = {"german": "de", "deutsch": "de", "english": "en", "englisch": "en", "french": "fr", "dutch": "nl",
             "spanish": "es", "italian": "it", "polish": "pl", "swedish": "sv", "danish": "da", "czech": "cs"}
PERIODS = {"year": "year", "annual": "year", "month": "month", "week": "week", "day": "day", "hour": "hour"}
_NAMES = "|".join(LANGUAGES)
_LEVEL = re.compile(rf"\b(?:(?P<a>{_NAMES})\b[^.\n]{{0,25}}?\b(?P<la>[ABC][12])\b|(?P<lb>[ABC][12])\b[^.\n]{{0,25}}?\b(?P<b>{_NAMES})\b"
                    rf"|(?:fluen(?:t|cy)|native|proficien(?:t|cy)|verhandlungssicher\w*|fließend\w*)\b[^.\n]{{0,20}}?\b(?P<c>{_NAMES})\b)", re.I)
# Only a sentence about visas or the right to work counts: "without sponsorship for an export license" is about goods.
_ABOUT = re.compile(r"\b(?:visas?|immigration|work (?:permits?|authori[sz]ation)|authori[sz]ed to work|right to work|employment)\b", re.I)
_BEFORE = re.compile(r"\b(?:not|unable|cannot|can't|don't|doesn't|won't|no|without)\b[^,]*$", re.I)
_AFTER = re.compile(r"^\S*[^,]{0,30}\b(?:not|unavailable)\b", re.I)
_MAIL = re.compile(r"[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")


class _Text(HTMLParser):
    """What a reader sees of a page. Scripts, styles, comments and images leave nothing behind."""

    BREAKS = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template", "noscript"):
            self.hidden += 1
        elif tag in self.BREAKS:
            self.parts.append("\n- " if tag == "li" else "\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template", "noscript"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def text(markup):
    parser = _Text()
    parser.feed(markup or "")
    parser.close()
    lines = (re.sub(r"[^\S\n]+", " ", line).strip() for line in "".join(parser.parts).splitlines())
    # The address of a recruiter is personal data and nobody needs it to judge a position.
    return _MAIL.sub("[address removed]", "\n".join(line for line in lines if line and line != "-"))


def get(address, **headers):
    if not address.startswith("https://"):
        raise ValueError("only https addresses are read")
    request = urllib.request.Request(address, headers={"User-Agent": "metron", **headers})
    with urllib.request.urlopen(request, timeout=60) as response:
        body = response.read(LARGEST + 1)
    if len(body) > LARGEST:
        raise ValueError(f"the answer is larger than {LARGEST} bytes")
    return body


def country(*names):
    """ISO 3166-1. Two letters count only where a feed calls them a code: CA is a country and a state."""
    for name in names:
        for part in reversed(re.split(r"[,;|/()]", name or "")):
            if code := COUNTRIES.get(part.strip().lower()):
                return code
    return None


def code(value):
    return value.upper() if value and re.fullmatch("[A-Za-z]{2}", value) else None


def mode(said, *hints):
    """remote, hybrid or onsite: what the field says, else a word in the place or title."""
    said = re.sub("[^a-z]", "", (said or "").lower())
    if said in ("remote", "hybrid", "onsite"):
        return said
    for hint in hints:
        for word in ("hybrid", "remote"):
            if re.search(rf"\b{word}\b", hint or "", re.I):
                return word
    return None


def day(value):
    """The date of an ISO text or of milliseconds."""
    if isinstance(value, int):
        return datetime.fromtimestamp(value / 1000, timezone.utc).date().isoformat()
    found = re.match(r"\d{4}-\d{2}-\d{2}", value or "")
    return found.group() if found else None


def period(value):
    return next((name for word, name in PERIODS.items() if word in (value or "").lower()), None)


def pay(low, high, currency, per):
    """A band only counts as a whole: a number without its currency or period says nothing."""
    low, high = (float(v) if v not in (None, "") else None for v in (low, high))
    if (low is None and high is None) or not currency or not period(per):
        return {}
    return {"salary_min": low, "salary_max": high, "currency": currency.upper(), "salary_period": period(per)}


def languages(body):
    found = {}
    for match in _LEVEL.finditer(body):
        name = match["a"] or match["b"] or match["c"]
        level = (match["la"] or match["lb"] or "").upper()
        key = LANGUAGES[name.lower()]
        found[key] = max(found.get(key, ""), level)
    return " ".join(sorted(f"{k}:{v}" if v else k for k, v in found.items())) or None


def sponsorship(body):
    # Half of the postings are typed with a curly apostrophe; "don’t sponsor" has to read as "don't sponsor".
    for clause in re.split(r"[.\n!?|;•]| [-–—] ", body.replace("’", "'")):
        word = re.search(r"\bsponsor", clause, re.I)
        if word and _ABOUT.search(clause) and not re.search(r"\bexport\b", clause, re.I):
            no = _BEFORE.search(clause[: word.start()]) or _AFTER.search(clause[word.start() :])
            return "refused" if no else "offered"
    return "offered" if re.search(r"\bvisa support\b", body, re.I) else None


def greenhouse(board):
    for job in json.loads(get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"))["jobs"]:
        offices = [o.get("name") or "" for o in job.get("offices") or []]
        place = (job.get("location") or {}).get("name") or ""
        stated = next((m["value"] for m in job.get("metadata") or [] if isinstance(m.get("value"), str)
                       and re.search("location type|workplace", m.get("name") or "", re.I)), None)
        yield {"id": job["id"], "employer": job.get("company_name"), "title": job["title"],
               "department": ", ".join(d["name"] for d in job.get("departments") or []),
               "work_mode": mode(stated, place, job["title"]), "country": country(place, *offices),
               "locations": "; ".join(dict.fromkeys([place, *offices])), "published_on": day(job.get("first_published")),
               "apply_url": job["absolute_url"], "description": text(html.unescape(job.get("content") or ""))}


def lever(board):
    for job in json.loads(get(f"https://api.lever.co/v0/postings/{board}?mode=json")):
        kinds, band = job.get("categories") or {}, job.get("salaryRange") or {}
        parts = [job.get("descriptionPlain"), *(f"{p['text']}\n{text(p['content'])}" for p in job.get("lists") or []),
                 job.get("additionalPlain")]
        yield {"id": job["id"], "title": job["text"], "department": kinds.get("team") or kinds.get("department"),
               "employment_type": kinds.get("commitment"),
               "work_mode": mode(job.get("workplaceType"), kinds.get("location")),
               "country": code(job.get("country")) or country(kinds.get("location")),
               "locations": "; ".join(kinds.get("allLocations") or [kinds.get("location") or ""]),
               "published_on": day(job.get("createdAt")), "apply_url": job["applyUrl"],
               "description": text(html.escape("\n".join(p for p in parts if p), quote=False).replace("\n", "<br>")),
               **pay(band.get("min"), band.get("max"), band.get("currency"), band.get("interval"))}


def ashby(board):
    address = f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true"
    for job in json.loads(get(address))["jobs"]:
        if job.get("isListed") is False:
            continue
        place = ((job.get("address") or {}).get("postalAddress")) or {}
        # Only the salary: equity and bonus are parts of the same list.
        bands = [c for c in (job.get("compensation") or {}).get("summaryComponents") or []
                 if c.get("compensationType") == "Salary"]
        yield {"id": job["id"], "title": job["title"], "department": job.get("department"),
               "employment_type": job.get("employmentType"),
               "work_mode": mode(job.get("workplaceType") or ("remote" if job.get("isRemote") else None), job.get("location")),
               "city": place.get("addressLocality"), "country": country(place.get("addressCountry"), job.get("location")),
               "locations": "; ".join([job.get("location") or "",
                                       *(s["location"] for s in job.get("secondaryLocations") or [])]),
               "published_on": day(job.get("publishedAt")), "apply_url": job["applyUrl"],
               "description": text(job.get("descriptionHtml")),
               **(pay(bands[0].get("minValue"), bands[0].get("maxValue"), bands[0].get("currencyCode"),
                      bands[0].get("interval")) if len(bands) == 1 else {})}


def workable(board):
    found = json.loads(get(f"https://apply.workable.com/api/v1/widget/accounts/{board}?details=true"))
    for job in found["jobs"]:
        places = [p for p in job.get("locations") or [] if not p.get("hidden")]
        yield {"id": job["shortcode"], "employer": found.get("name"), "title": job["title"],
               "department": job.get("department"), "employment_type": job.get("employment_type"),
               "work_mode": "remote" if job.get("telecommuting") else None, "city": job.get("city"),
               "country": code((places or [{}])[0].get("countryCode")) or country(job.get("country")),
               "locations": "; ".join(", ".join(filter(None, (p.get("city"), p.get("country")))) for p in places),
               "published_on": day(job.get("published_on")), "apply_url": job["application_url"],
               "description": text(job.get("description"))}


def recruitee(board):
    for job in json.loads(get(f"https://{board}.recruitee.com/api/offers/"))["offers"]:
        said = next((name for name, on in (("hybrid", job.get("hybrid")), ("remote", job.get("remote")),
                                           ("onsite", job.get("on_site"))) if on), None)
        band = job.get("salary") or {}
        yield {"id": job["id"], "employer": job.get("company_name"), "title": job["title"],
               "department": job.get("department"), "employment_type": job.get("employment_type_code"),
               "work_mode": said, "city": job.get("city"), "country": code(job.get("country_code")),
               "locations": job.get("location"), "published_on": day(job.get("published_at")),
               "apply_url": job["careers_apply_url"],
               "description": text(f"{job.get('description') or ''}<br>{job.get('requirements') or ''}"),
               **pay(band.get("min"), band.get("max"), band.get("currency"), band.get("period"))}


def smartrecruiters(board):
    base = f"https://api.smartrecruiters.com/v1/companies/{board}/postings"
    listed, total = [], 1
    while len(listed) < total:
        page = json.loads(get(f"{base}?limit=100&offset={len(listed)}"))
        total = page["totalFound"]
        if not page["content"]:
            break
        listed += page["content"]
    if len(listed) != total or not listed:  # a company that does not exist has 0 positions here, not an error
        raise ValueError(f"{total} positions announced, {len(listed)} received")
    with ThreadPoolExecutor(4) as pool:
        jobs = list(pool.map(lambda job: json.loads(get(f"{base}/{job['id']}")), listed))
    for job in jobs:
        place, parts = job.get("location") or {}, ((job.get("jobAd") or {}).get("sections")) or {}
        yield {"id": job["id"], "employer": job["company"]["name"], "title": job["name"],
               "department": (job.get("department") or {}).get("label"),
               "employment_type": (job.get("typeOfEmployment") or {}).get("label"),
               "work_mode": "remote" if place.get("remote") else "hybrid" if place.get("hybrid") else None,
               "city": place.get("city"), "country": code(place.get("country")), "locations": place.get("fullLocation"),
               "published_on": day(job.get("releasedDate")), "apply_url": job.get("applyUrl") or job.get("postingUrl"),
               "description": text("<br>".join(p.get("text") or "" for p in parts.values() if isinstance(p, dict)))}


def tree(body):
    if b"<!DOCTYPE" in body[:2000].upper() or b"<!ENTITY" in body.upper():
        raise ValueError("a feed with its own entities is not read")
    return ET.fromstring(body)


def personio(board):
    host = board if "." in board else f"{board}.jobs.personio.de"
    if not re.fullmatch(r"[a-z0-9-]+\.jobs\.personio\.(?:de|com)", host):
        raise ValueError("a Personio board is name.jobs.personio.de or .com")
    positions, bodies = {}, {}
    for language in ("de", "en"):  # a text is only sent in the language that is asked for, and is empty in the others
        for job in tree(get(f"https://{host}/xml?language={language}")).iter("position"):
            key = (job.findtext("id") or "").strip()
            positions[key] = job
            if body := "<br>".join(n.text or "" for d in job.iter("jobDescription") for n in d):
                bodies[key] = body
    for key, job in positions.items():
        def one(name, job=job):
            return (job.findtext(name) or "").strip() or None

        offices = [o.text for o in job.iter("office") if o.text]
        yield {"id": key, "employer": one("subcompany"), "title": one("name"), "department": one("department"),
               "employment_type": one("schedule"), "work_mode": mode(None, *offices, one("name")),
               "city": offices[0] if offices else None, "country": country(*offices), "locations": "; ".join(offices),
               "published_on": day(one("createdAt")), "apply_url": one("applyUrl") or f"https://{host}/job/{key}",
               "description": text(bodies.get(key))}


def hn(board):
    if board != "whoishiring":
        raise ValueError("the only thread that is read is hn:whoishiring")
    api = "https://hn.algolia.com/api/v1"
    threads = json.loads(get(f"{api}/search_by_date?tags=story,author_whoishiring&hitsPerPage=10"))["hits"]
    thread = next(t["objectID"] for t in threads if "who is hiring" in t["title"].lower())
    for post in json.loads(get(f"{api}/items/{thread}"))["children"]:
        body = text(post.get("text"))
        if not body:  # deleted
            continue
        first = body.split("\n")[0]
        parts = [p.strip() for p in first.split("|")]
        named = len(parts) > 1
        link = re.search(r'href="(https:[^"]+)"', post["text"])
        yield {"id": post["id"], "employer": parts[0] if named else None, "title": (parts[1] if named else first)[:300],
               "work_mode": mode(None, first), "country": country(*parts[2:]), "locations": "; ".join(parts[2:]),
               "published_on": day(post["created_at"]), "description": body,
               "apply_url": html.unescape(link.group(1)) if link else f"https://news.ycombinator.com/item?id={post['id']}"}


def rss(address):
    root = tree(get(address))
    atom = "{http://www.w3.org/2005/Atom}"
    for item in [*root.iter("item"), *root.iter(f"{atom}entry")]:
        def one(*names, item=item):
            return next((v.strip() for n in names if (v := item.findtext(n) or item.findtext(atom + n))), None)

        link = one("link") or next((e.get("href") for e in item.iter(f"{atom}link")), None)
        body = text(one("description", "summary", "content"))
        said = one("pubDate")
        yield {"id": one("guid", "id") or link, "employer": one("{http://purl.org/dc/elements/1.1/}creator", "company"),
               "title": one("title"), "work_mode": mode(None, one("title")), "country": country(one("location")),
               "locations": one("location"), "apply_url": link, "description": body,
               "published_on": datetime.strptime(said[5:16], "%d %b %Y").date().isoformat()
               if said and re.match(r"\w{3}, \d{2} \w{3} \d{4}", said) else day(one("published", "updated"))}


def page(address):
    body = get(address).decode("utf-8", "replace")
    found = []
    for block in re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", body, re.S | re.I):
        value = json.loads(block)
        for one in value if isinstance(value, list) else value.get("@graph", [value]):
            if one.get("@type") == "JobPosting":
                found.append(one)
    if len(found) != 1:
        raise ValueError(f"one JobPosting expected in the page, found {len(found)}")
    yield posting(found[0], address)


def posting(job, address):
    """One schema.org JobPosting."""
    places = job.get("jobLocation") or []
    places = [(p.get("address") or {}) for p in (places if isinstance(places, list) else [places])]
    first = places[0] if places else {}
    where = first.get("addressCountry")
    where = where.get("name") if isinstance(where, dict) else where
    band = job.get("baseSalary") or {}
    value = band.get("value") if isinstance(band.get("value"), dict) else {}
    kinds = job.get("employmentType")
    return {"id": address, "employer": (job.get("hiringOrganization") or {}).get("name"), "title": job.get("title"),
            "employment_type": (", ".join(kinds) if isinstance(kinds, list) else str(kinds)) if kinds else None,
            "work_mode": "remote" if job.get("jobLocationType") == "TELECOMMUTE" else None,
            "city": first.get("addressLocality"), "country": code(where) or country(where),
            "locations": "; ".join(filter(None, (p.get("addressLocality") for p in places))),
            "published_on": day(job.get("datePosted")), "apply_url": address, "description": text(job.get("description")),
            **pay(value.get("minValue"), value.get("maxValue"), band.get("currency"), value.get("unitText"))}


def softgarden(board):
    for entry in json.loads(get(f"https://{board}.career.softgarden.de/jobs.feed.json"))["dataFeedElement"]:
        job = entry["item"]
        yield {**posting(job, job["url"]), "id": job["identifier"]["value"]}


def join(board):
    """JOIN has no feed. Its page of an employer carries the list as data, and each posting describes itself."""
    names = []
    for number in range(1, 41):
        body = get(f"https://join.com/companies/{board}?page={number}").decode("utf-8", "replace")
        found = re.search(r'"jobs":(\{"items":\[)', body)
        if not found:
            raise ValueError("the page has no list of positions")
        listed, _ = json.JSONDecoder().raw_decode(body, found.start(1))
        names += [job["idParam"] for job in listed["items"]]
        if number >= listed["pagination"]["pageCount"]:
            break
    names = list(dict.fromkeys(names))
    with ThreadPoolExecutor(4) as pool:
        for name, found in zip(names, pool.map(lambda n: list(page(f"https://join.com/companies/{board}/{n}")), names), strict=True):
            yield {**found[0], "id": name.split("-")[0]}


def words(search):
    """("what", "where") of ``what@where``."""
    what, _, where = search.partition("@")
    return unquote_plus(what).strip(), unquote_plus(where).strip()


def says(body, wanted):
    """Whether every word is there. Case does not matter; a part of a word counts, as German puts words together."""
    return all(word in (body or "").casefold() for word in wanted.casefold().split())


def arbeitsagentur(search):
    """The search that the public site of the agency uses, with the key that this site gives to everybody. The agency
    promises nothing about it, so it may change."""
    what, where = words(search)
    where, _, around = where.partition("~")
    if not what or around and not re.fullmatch(r"\d{1,3}", around):
        raise ValueError("expected what@where or what@where~km")
    key, base = {"X-API-Key": "jobboerse-jobsuche"}, "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc"
    place = f"&wo={quote(where)}&umkreis={around or 25}" if where else ""
    listed = []
    for number in range(1, 3):  # at most 200, the best ones first: a search that finds more is too wide to be read
        found = json.loads(get(f"{base}/v6/jobs?was={quote(what)}{place}&angebotsart=1&page={number}&size=100", **key))
        listed += found.get("ergebnisliste") or []
        if len(listed) >= found["maxErgebnisse"] or not found.get("ergebnisliste"):
            break

    def details(job):
        try:
            name = base64.b64encode(job["referenznummer"].encode()).decode()
            return json.loads(get(f"{base}/v4/jobdetails/{quote(name)}", **key))
        except (OSError, ValueError):  # it was taken down a moment ago; what the list says is still true
            return {}

    with ThreadPoolExecutor(4) as pool:
        more = list(pool.map(details, listed))
    for job, detail in zip(listed, more, strict=True):
        places = [p.get("adresse") or {} for p in job.get("stellenlokationen") or []]
        first = places[0] if places else {}
        number = job["referenznummer"]
        link = job.get("externeURL") or detail.get("externeURL") or ""
        yield {"id": number, "employer": job.get("firma"), "title": job["stellenangebotsTitel"],
               "department": job.get("hauptberuf"),
               "employment_type": ", ".join(n for n, on in (("Vollzeit", job.get("arbeitszeitVollzeit")),
                                            ("befristet", job.get("vertragsdauer") == "BEFRISTET")) if on) or None,
               # "Possible" is not remote: the share of days at home is rarely everything.
               "work_mode": ("remote" if job.get("homeofficeprozent") == 100 else "hybrid") if job.get("homeofficemoeglich") else None,
               "city": first.get("ort"), "country": country(first.get("land")),
               "locations": "; ".join(dict.fromkeys(p["ort"] for p in places if p.get("ort"))),
               "published_on": day(job.get("datumErsteVeroeffentlichung")),
               "apply_url": link if link.startswith("https://") else f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{quote(number)}",
               "description": text(html.escape(detail.get("stellenangebotsBeschreibung") or "", quote=False).replace("\n", "<br>")),
               **pay(job.get("gehaltsspanneVon"), job.get("gehaltsspanneBis"), "EUR",
                     {"JAHRESGEHALT": "year", "MONATSGEHALT": "month", "STUNDENLOHN": "hour"}.get(job.get("verguetungsangabe")))}


def arbeitnow(search):
    what, where = words(search)
    address = "https://www.arbeitnow.com/api/job-board-api"
    for number in range(1, 6):  # 300 on each page, the newest first
        found = json.loads(get(f"{address}?page={number}"))
        for job in found["data"]:
            raw = job.get("description") or ""
            body = text(html.unescape(raw) if re.match(r"\s*&lt;", raw) else raw)  # some employers escape it twice
            if not says(" ".join([job["title"], *(job.get("tags") or []), body]), what) or not says(job.get("location"), where):
                continue
            yield {"id": job["slug"], "employer": job.get("company_name"), "title": job["title"],
                   "employment_type": ", ".join(job.get("job_types") or []) or None,
                   "work_mode": "remote" if job.get("remote") else None, "city": job.get("location"),
                   "country": country(job.get("location")), "locations": job.get("location"),
                   "published_on": day(job["created_at"] * 1000), "apply_url": job["url"], "description": body}
        if not (found.get("links") or {}).get("next"):
            break


def germantechjobs(search):
    """The title has it all: ``Title @ Employer [85.500 - 114.000 €]``."""
    what, where = words(search)
    for job in rss("https://germantechjobs.de/rss"):
        found = re.fullmatch(r"(?P<title>.+) @ (?P<employer>.+?)(?: \[(?P<low>[\d.]+) - (?P<high>[\d.]+) €\])?", job["title"] or "")
        if not found or not says(f"{job['title']} {job['description']}", what) or not says(job["description"], where):
            continue
        low, high = (v.replace(".", "") if v else None for v in (found["low"], found["high"]))
        yearly = re.search(r"€ per year", job["description"])
        yield {**job, "title": found["title"], "employer": found["employer"], "country": "DE",
               "apply_url": job["apply_url"].split("?")[0], "id": job["id"].split("?")[0],
               **(pay(low, high, "EUR", "year") if yearly else {})}


def bund(search):
    """service.bund.de searches in the whole text, which its feed does not have."""
    what, where = words(search)
    if not what:
        raise ValueError("expected what or what@where")
    place = f"&place={quote(where)}" if where else ""
    for job in rss(f"https://service.bund.de/export/job.rss?q={quote(what)}{place}"):
        yield {**job, "country": "DE"}


def berlinstartupjobs(category):
    for job in rss(f"https://berlinstartupjobs.com/{category}/feed/"):
        title, _, employer = (job["title"] or "").rpartition(" // ")
        yield {**job, "title": title or job["title"], "employer": employer if title else None, "city": "Berlin", "country": "DE",
               "locations": "Berlin"}


READERS = {f.__name__: f for f in (greenhouse, lever, ashby, workable, recruitee, smartrecruiters, personio, softgarden, join,
                                   arbeitsagentur, arbeitnow, germantechjobs, bund, berlinstartupjobs, hn, rss, page)}
#: These find positions of many employers. The name of the search is not the name of an employer.
SEARCHES = ("arbeitsagentur", "arbeitnow", "germantechjobs", "bund")
MANY = (*SEARCHES, "berlinstartupjobs", "hn", "rss", "page")


def rows(name):
    """The rows of one board. ``name`` is ``system:board``."""
    ats, _, board = name.partition(":")
    own = {"ats": ats, "board": board}
    try:
        if ats not in READERS:
            raise ValueError(f"unknown system; there are {', '.join(READERS)}")
        if ats in SEARCHES:
            if not re.fullmatch(r"[\w.,+#/&()%@~-]{1,120}", board):
                raise ValueError("this is no search")
        elif ats not in ("rss", "page") and not re.fullmatch(r"[A-Za-z0-9._-]+", board):
            raise ValueError("this is no name of a board")
        found = []
        for job in READERS[ats](board):
            body = job.get("description") or ""
            job["employer"] = job.get("employer") or (None if ats in MANY else board)
            found.append({**own, **job, "vacancy_id": f"{ats}:{board}:{job['id']}", "sponsorship": sponsorship(body),
                          "languages": languages(body)})
        return list({job["vacancy_id"]: job for job in found}.values()), True  # a list that moves can name one twice
    except Exception as error:  # noqa: BLE001 - one broken board must not hide the others; it is told in its row
        reason = f"{type(error).__name__}: {error}"[:300]
        return [{**own, "vacancy_id": f"{ats}:{board}:unread", "problem": reason}], False


def fetch(settings, target):
    boards = list(dict.fromkeys(os.environ.get("CAREER_BOARDS", "").split()))
    if not boards:
        raise ValueError("CAREER_BOARDS is empty; an example is greenhouse:acme lever:globex")
    with ThreadPoolExecutor(6) as pool:
        found = list(pool.map(rows, boards))
    if not any(good for _, good in found):
        raise ValueError(f"none of the {len(boards)} boards can be read; the first says {found[0][0][0]['problem']}")
    with open(target, "w", encoding="utf-8", newline="") as stream:
        out = csv.DictWriter(stream, COLUMNS, extrasaction="ignore")
        out.writeheader()
        for one, _ in found:
            out.writerows(one)
