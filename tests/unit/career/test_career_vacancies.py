"""The career_vacancies area: what is read from each feed, and what its SQL keeps.

The answers are small pieces in the form the publishers sent on 2026-12-28. The network is never used.
"""

import csv
import json
import runpy
import tomllib
from pathlib import Path

import duckdb
import pytest

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "areas/career_vacancies").is_dir())
AREA = ROOT / "areas/career_vacancies"

GREENHOUSE = {"jobs": [{
    "id": 7, "title": "Systems Engineer", "company_name": "Acme", "location": {"name": "Hybrid"},
    "offices": [{"name": "Amsterdam, Netherlands"}], "departments": [{"name": "Core"}], "metadata": [],
    "first_published": "2026-12-15T11:14:49-05:00", "absolute_url": "https://boards.greenhouse.io/acme/jobs/7",
    "content": "&lt;p&gt;Write to jobs@acme.example&lt;/p&gt;&lt;script&gt;track()&lt;/script&gt;&lt;p&gt;German B2 is needed&lt;/p&gt;"}]}
LEVER = [{"id": "a1", "text": "Verification Engineer", "country": "DE", "workplaceType": "on-site", "createdAt": 1786469891368,
          "categories": {"location": "Berlin", "team": "R&D", "commitment": "Full-time"}, "applyUrl": "https://jobs.lever.co/acme/a1/apply",
          "descriptionPlain": "C < D and proofs", "lists": [{"text": "You", "content": "<li>Lean</li>"}],
          "salaryRange": {"min": 90000, "max": 120000, "currency": "EUR", "interval": "per-year-salary"}}]


def ashby(components, **more):
    return {"jobs": [{"id": "u1", "title": "Engineer", "location": "Berlin", "isRemote": True, "workplaceType": "Hybrid",
                      "address": {"postalAddress": {"addressCountry": "Germany", "addressLocality": "Berlin"}},
                      "publishedAt": "2026-11-05T02:20:02Z", "applyUrl": "https://jobs.ashbyhq.com/acme/u1/application",
                      "descriptionHtml": "<p>x</p>", "compensation": {"summaryComponents": components}, **more}]}


SALARY = {"compensationType": "Salary", "interval": "1 YEAR", "currencyCode": "EUR", "minValue": 100000, "maxValue": 130000}
RECRUITEE = {"offers": [{"id": 5, "title": "Engineer", "company_name": "Acme", "hybrid": True, "country_code": "NL",
                         "careers_apply_url": "https://jobs.acme.example/o/x/c/new", "description": "<p>a</p>", "requirements": "<p>b</p>",
                         "published_at": "2026-12-24 12:38:44 UTC",
                         "salary": {"min": "100000", "max": "120000", "period": "year", "currency": "EUR"}}]}
WORKABLE = {"name": "Acme", "jobs": [{"shortcode": "AB1", "title": "Engineer", "telecommuting": True, "country": "France", "city": "Paris",
                                      "application_url": "https://apply.workable.com/j/AB1/apply", "published_on": "2026-05-29",
                                      "locations": [{"country": "France", "countryCode": "FR", "city": "Paris"}], "description": "<p>x</p>"}]}


def personio(language):
    body = "<jobDescription><name>Rolle</name><value><![CDATA[<p>Hallo</p>]]></value></jobDescription>" if language == "de" else ""
    return (f"<workzag-jobs><position><id>9</id><subcompany>Acme SE</subcompany><office>Munich, Germany</office><name>Engineer</name>"
            f"<jobDescriptions>{body}</jobDescriptions><createdAt>2026-12-03T10:48:46+00:00</createdAt></position></workzag-jobs>")


PAGE = """<html><script type="application/ld+json">{"@type": "JobPosting", "title": "Fellow", "datePosted": "2026-12-01",
  "hiringOrganization": {"name": "Institute"}, "jobLocation": {"address": {"addressCountry": "AT", "addressLocality": "Vienna"}},
  "description": "<p>Proofs</p>"}</script></html>"""
RSS = """<rss><channel><item><title>Postdoc</title><link>https://example.org/1</link><guid>g1</guid>
  <pubDate>Mon, 07 Dec 2026 10:00:00 +0000</pubDate><description>&lt;p&gt;Logic&lt;/p&gt;</description></item></channel></rss>"""


@pytest.fixture
def connector():
    return runpy.run_path(str(AREA / "connector.py"))


@pytest.fixture
def serve(connector):
    """Give the connector answers instead of the network. ``answers``: a part of the address, and what comes back."""
    def use(answers):
        def get(address, **_):
            for part, body in answers.items():
                if part in address:
                    if isinstance(body, Exception):
                        raise body
                    return (body if isinstance(body, str) else json.dumps(body)).encode()
            raise OSError(f"HTTP Error 404: {address}")

        connector["rows"].__globals__["get"] = get
        return connector["rows"]
    return use


def one(rows, name):
    found, good = rows(name)
    assert good, found
    assert len(found) == 1
    return found[0]


def test_greenhouse_leaves_out_scripts_and_the_address_of_the_recruiter(serve):
    row = one(serve({"greenhouse": GREENHOUSE}), "greenhouse:acme")
    assert (row["vacancy_id"], row["employer"], row["work_mode"], row["country"]) == ("greenhouse:acme:7", "Acme", "hybrid", "NL")
    assert row["description"] == "Write to [address removed]\nGerman B2 is needed" and row["languages"] == "de:B2"
    assert row["published_on"] == "2026-12-15"


def test_lever(serve):
    row = one(serve({"lever": LEVER}), "lever:acme")
    assert (row["employer"], row["work_mode"], row["country"]) == ("acme", "onsite", "DE")
    assert (row["salary_min"], row["salary_max"], row["currency"], row["salary_period"]) == (90000, 120000, "EUR", "year")
    assert "C < D and proofs" in row["description"] and "- Lean" in row["description"]


def test_ashby_takes_the_stated_mode_and_only_the_salary(serve):
    equity = {"compensationType": "EquityPercentage", "interval": "NONE", "minValue": 1, "maxValue": 2}
    row = one(serve({"ashby": ashby([SALARY, equity])}), "ashby:acme")
    assert (row["work_mode"], row["country"], row["salary_max"]) == ("hybrid", "DE", 130000)
    # Two bands are two places or levels. Neither is "the" salary.
    assert "salary_max" not in one(serve({"ashby": ashby([SALARY, SALARY | {"currencyCode": "USD"}])}), "ashby:acme")
    assert serve({"ashby": ashby([], isListed=False)})("ashby:acme") == ([], True)


def test_recruitee_workable_personio(serve):
    rows = serve({"recruitee": RECRUITEE, "workable": WORKABLE, "language=de": personio("de"), "language=en": personio("en")})
    assert one(rows, "recruitee:acme")["salary_max"] == 120000
    assert (one(rows, "workable:acme")["country"], one(rows, "workable:acme")["work_mode"]) == ("FR", "remote")
    row = one(rows, "personio:acme")
    assert (row["description"], row["country"], row["employer"]) == ("Rolle\nHallo", "DE", "Acme SE")


def test_smartrecruiters_reads_every_page(serve):
    listed = [{"id": str(n)} for n in range(3)]
    job = {"company": {"name": "Acme"}, "name": "Engineer", "location": {"country": "pl", "remote": True}, "applyUrl": "https://x.example/1"}
    rows = serve({"offset=0": {"totalFound": 3, "content": listed[:2]}, "offset=2": {"totalFound": 3, "content": listed[2:]},
                  **{f"postings/{n}": job | {"id": str(n)} for n in range(3)}})
    found, good = rows("smartrecruiters:acme")
    assert good and [r["vacancy_id"][-1] for r in found] == ["0", "1", "2"] and found[0]["country"] == "PL"
    # A company that does not exist is answered with 0 positions and not with an error.
    assert serve({"offset": {"totalFound": 0, "content": []}})("smartrecruiters:nobody")[1] is False


def test_threads_feeds_and_pages(serve):
    thread = {"children": [{"id": 1, "created_at": "2026-12-01T00:00:00Z",
                            "text": "Acme | Engineer | Berlin, Germany | REMOTE<p>See <a href=\"https:&#x2F;&#x2F;acme.example&#x2F;j\">x</a>"},
                           {"id": 2, "created_at": "2026-12-01T00:00:00Z", "text": None}]}
    rows = serve({"search_by_date": {"hits": [{"title": "Ask HN: Who wants to be hired?", "objectID": "8"},
                                              {"title": "Ask HN: Who is hiring? (December 2026)", "objectID": "9"}]},
                  "items/9": thread, "feed": RSS, "page": PAGE})
    row = one(rows, "hn:whoishiring")
    assert (row["employer"], row["title"], row["country"], row["work_mode"]) == ("Acme", "Engineer", "DE", "remote")
    assert row["apply_url"] == "https://acme.example/j"
    row = one(rows, "rss:https://example.org/feed")
    assert (row["title"], row["employer"], row["published_on"]) == ("Postdoc", None, "2026-12-07")  # nobody is named
    row = one(rows, "page:https://example.org/page")
    assert (row["employer"], row["country"], row["city"]) == ("Institute", "AT", "Vienna")


# Germany

AGENCY = {"maxErgebnisse": 1, "ergebnisliste": [{
    "referenznummer": "10001-1-S", "stellenangebotsTitel": "Softwareentwickler (m/w/d)", "firma": "Acme GmbH", "hauptberuf": "Softwareentwickler/in",
    "arbeitszeitVollzeit": True, "vertragsdauer": "BEFRISTET", "verguetungsangabe": "JAHRESGEHALT", "gehaltsspanneVon": 72600.0,
    "gehaltsspanneBis": 83000.0, "homeofficemoeglich": True, "homeofficeprozent": 50, "datumErsteVeroeffentlichung": "2026-12-15",
    "stellenlokationen": [{"adresse": {"ort": "Berlin", "land": "DEUTSCHLAND"}}]}]}
SOFTGARDEN = {"dataFeedElement": [{"item": {"@type": "JobPosting", "title": "Engineer", "identifier": {"value": 63},
              "url": "https://acme.career.softgarden.de/jobs/63/x/", "hiringOrganization": {"name": "Acme SE"}, "employmentType": ["FULL_TIME"],
              "datePosted": "2026-12-22T15:09:43+01:00", "jobLocation": {"address": {"addressCountry": "DE", "addressLocality": "Köln"}},
              "description": "<b>Du</b>"}}]}
TECH_JOBS = """<rss><channel>%s</channel></rss>""" % "".join(
    f"<item><title>{title}</title><link>https://germantechjobs.de/jobs/{n}?utm_source=x</link><guid>https://germantechjobs.de/jobs/{n}?u</guid>"
    f"<pubDate>Sun, 27 Dec 2026 14:44:28 GMT</pubDate><description>Salary: € per year. {text}</description></item>"
    for n, title, text in [(1, "Cloud Security Architect @ Acme Digits [85.500 - 114.000 €]", "München"), (2, "Security @ Other", "Berlin")])


def test_the_federal_employment_agency(serve):
    rows = serve({"/v6/jobs?was=C%2B%2B%20Entwickler&wo=Bad%20Homburg&umkreis=50": AGENCY,
                  "/v4/jobdetails/MTAwMDEtMS1T": {"stellenangebotsBeschreibung": "**Wir** suchen\nEnglisch B2"}})
    row = one(rows, "arbeitsagentur:C%2B%2B+Entwickler@Bad+Homburg~50")
    assert (row["employer"], row["city"], row["country"], row["work_mode"]) == ("Acme GmbH", "Berlin", "DE", "hybrid")
    assert (row["salary_min"], row["salary_max"], row["currency"], row["salary_period"]) == (72600, 83000, "EUR", "year")
    assert row["apply_url"] == "https://www.arbeitsagentur.de/jobsuche/jobdetail/10001-1-S" and row["languages"] == "en:B2"
    linked = {**AGENCY["ergebnisliste"][0], "externeURL": "https://acme.example/job/1"}
    row = one(serve({"/v6/jobs": {**AGENCY, "ergebnisliste": [linked]}}), "arbeitsagentur:Entwickler")  # and without its details
    assert row["apply_url"] == "https://acme.example/job/1" and not row["description"]


def test_german_boards(serve):
    now = {"data": [{"slug": s, "title": "Engineer", "company_name": "Acme", "location": where, "tags": ["Rust"], "job_types": [], "remote": False,
                     "created_at": 1798452063, "url": f"https://www.arbeitnow.com/jobs/{s}", "description": body}
                    for s, where, body in [("a", "Berlin", "&lt;p&gt;Hallo&lt;/p&gt;"), ("b", "Köln", "<p>x</p>")]], "links": {"next": None}}
    startup = RSS.replace("Postdoc", "Tech Lead // GETAWAY")
    rows = serve({"arbeitnow": now, "germantechjobs": TECH_JOBS, "job.rss?q=Informatik&place=Bonn": RSS, "berlinstartupjobs.com/engineering/": startup,
                  "acme.career.softgarden.de": SOFTGARDEN})
    row = one(rows, "arbeitnow:rust@berlin")
    assert (row["id"], row["description"], row["published_on"]) == ("a", "Hallo", "2026-12-28")
    row = one(rows, "germantechjobs:security@München")
    assert (row["title"], row["employer"], row["salary_min"], row["country"]) == ("Cloud Security Architect", "Acme Digits", 85500, "DE")
    assert row["apply_url"] == "https://germantechjobs.de/jobs/1"
    assert one(rows, "bund:Informatik@Bonn")["employer"] is None  # and not the words of the search
    assert one(rows, "berlinstartupjobs:engineering")["employer"] == "GETAWAY"
    row = one(rows, "softgarden:acme")
    assert (row["vacancy_id"], row["city"], row["employment_type"]) == ("softgarden:acme:63", "Köln", "FULL_TIME")


def test_join_reads_the_list_and_each_posting(serve):
    def listed(number):
        return ('<script type="application/json">{"jobs":{"items":[{"idParam":"%d-engineer"}],"pagination":{"pageCount":2}},"x":1}</script>' % number)

    found, good = serve({"acme?page=1": listed(1), "acme?page=2": listed(2), "acme/1-engineer": PAGE, "acme/2-engineer": PAGE})("join:acme")
    assert good and [r["vacancy_id"] for r in found] == ["join:acme:1", "join:acme:2"]
    assert found[0]["apply_url"] == "https://join.com/companies/acme/1-engineer" and found[0]["title"] == "Fellow"


@pytest.mark.parametrize(("said", "found"), [
    ("Visa sponsorship is available.", "offered"),
    ("We don’t sponsor visas", "refused"),  # curly, as most people type it
    ("We don't sponsor visas", "refused"),
    ("Visa sponsorship is NOT provided for this position", "refused"),
    ("Authorized to work in the US without company sponsorship", "refused"),
    ("€10k bonus - Visa sponsorship + relocation - No clients, no deadlines", "offered"),
    ("No clients, and visa sponsorship", "offered"),
    ("able to receive this technology under export laws without sponsorship for an export license", None),
    ("We sponsor local meetups", None),
    ("", None),
])
def test_sponsorship_is_about_visas(connector, said, found):
    assert connector["sponsorship"](said) == found


def test_a_band_without_currency_or_period_is_no_salary(connector):
    assert connector["pay"](1, 2, None, "year") == {} == connector["pay"](1, 2, "EUR", None) == connector["pay"](None, None, "EUR", "year")


def test_two_letters_are_a_country_only_as_a_code(connector):
    assert connector["country"]("San Francisco, CA") is None
    assert connector["country"]("Toronto, Canada") == "CA"


@pytest.mark.parametrize("name", ["greenhouse:../../etc", "unknown:x", "personio:evil.example", "page:http://plain.example", "hn:someone",
                                  "arbeitsagentur:@Berlin", "arbeitsagentur:x@Berlin~far", "bund:", "arbeitnow:a?b", "softgarden:a/b"])
def test_a_board_that_makes_no_sense_is_told_and_not_fetched(connector, name):
    def get(address, **_):
        if not address.startswith("https://"):
            raise ValueError("only https addresses are read")
        raise AssertionError(address)

    connector["rows"].__globals__["get"] = get
    (row,), good = connector["rows"](name)
    assert not good and row["problem"].startswith("ValueError") and "title" not in row


def test_a_feed_with_its_own_entities_is_refused(serve):
    (row,), good = serve({"feed": '<!DOCTYPE x [<!ENTITY a "b">]><rss/>'})("rss:https://example.org/feed")
    assert not good and "entities" in row["problem"]


def test_one_broken_board_hides_nothing_and_all_broken_stop(serve, connector, tmp_path, monkeypatch):
    serve({"lever": LEVER})
    out = tmp_path / "out"
    monkeypatch.setenv("CAREER_BOARDS", "lever:acme greenhouse:gone lever:acme")
    connector["fetch"]({}, str(out))
    with open(out, encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [(r["vacancy_id"], bool(r["title"])) for r in rows] == [("lever:acme:a1", True), ("greenhouse:gone:unread", False)]
    monkeypatch.setenv("CAREER_BOARDS", "greenhouse:gone")
    with pytest.raises(ValueError, match="none of the 1 boards"):
        connector["fetch"]({}, str(out))
    monkeypatch.setenv("CAREER_BOARDS", " ")
    with pytest.raises(ValueError, match="CAREER_BOARDS is empty"):
        connector["fetch"]({}, str(out))


def test_the_sql_gives_the_columns_of_the_contract_and_the_audits_find_bad_rows(serve, tmp_path):
    tables = {t["id"]: t for t in tomllib.loads((AREA / "sources.toml").read_text())["tables"]}
    found, _ = serve({"lever": LEVER})("lever:acme")
    out = tmp_path / "raw.csv"
    with open(out, "w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, runpy.run_path(str(AREA / "connector.py"))["COLUMNS"], extrasaction="ignore")
        writer.writeheader()
        writer.writerows([*found, found[0] | {"vacancy_id": "bad", "salary_min": 200000}])
    db = duckdb.connect()
    db.execute("CREATE TABLE raw AS SELECT * FROM read_csv(?, all_varchar=true)", [str(out)])
    home = AREA / "sql/job_vacancies"
    db.execute(f"CREATE TABLE gold AS {(home / '30_gold.sql').read_text()}")
    db.execute("ALTER TABLE gold ALTER salary_min TYPE DOUBLE")
    db.execute("ALTER TABLE gold ALTER salary_max TYPE DOUBLE")
    names = [r[0] for r in db.execute("DESCRIBE gold").fetchall()]
    assert names == [c["name"] for c in tables["job_vacancies"]["columns"]]
    audits = [s for s in (home / "40_audits.sql").read_text().split(";") if s.strip()]
    assert [len(db.execute(s).fetchall()) for s in audits] == [1, 0, 0]


def test_an_employer_gets_an_identifier_only_if_its_name_is_unambiguous():
    db = duckdb.connect()
    db.execute("CREATE TABLE vacancies AS SELECT * FROM (VALUES ('Acme GmbH'), ('Acme GmbH'), ('Twin AG'), (NULL), ('Nobody')) t(employer)")
    db.execute("""CREATE TABLE identifiers AS SELECT * FROM (VALUES
        ('d000:org:1', 'organization', 'ACME', 'L1', 'Q1', NULL), ('d000:org:2', 'organization', 'Twin Inc', NULL, 'Q2', NULL),
        ('d000:org:3', 'organization', 'Twin', NULL, 'Q3', NULL), ('d000:x', 'concept', 'Nobody', NULL, 'Q4', NULL))
        t(entity_id, entity_kind, canonical_name, lei, wikidata_qid, ror_id)""")
    rows = db.execute(f"SELECT employer, d000_id, open_positions FROM ({(AREA / 'sql/vacancy_employers/30_gold.sql').read_text()}) ORDER BY 1").fetchall()
    assert rows == [("Acme GmbH", "d000:org:1", 2), ("Nobody", None, 1), ("Twin AG", None, 1)]
