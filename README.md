# Backlink Pre-Flight Crawlability Audit & CIS Payout Registry (2026)

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24589015.svg)](https://doi.org/10.5281/zenodo.24589015)

Open technical SEO datasets and a zero-dependency Python CLI tool maintained by **LifePosition Editorial** ([methodology & editorial disclosure](https://lifeposition.ru/o-proekte.html)).

## Motivation

In third-party backlink workflows, checking only `HTTP 200 OK` hides the majority of indexing failures. Across **388 live technical observations spanning 110 public publishing hosts** audited in November 2026:

- **338 / 388 observations (87.1%)** returned `HTTP 200 OK`.
- **51 / 388 observations (13.1%, 13 hosts)** were blocked from crawling by `robots.txt` rules (evaluated under RFC 9309 wildcard and longest-match rules).
- **10 / 388 observations (2.6%, 7 hosts)** carried `noindex` directives in HTML `<meta>` tags or `X-Robots-Tag` HTTP headers.
- **141 / 388 observations (36.3%)** stripped or omitted the target link entirely.
- **105 / 388 observations (27.1%)** rendered the URL only as unlinked plaintext rather than an HTML `<a href>`.
- **134 / 388 observations (34.5%)** delivered an actual clickable HTML `<a href>` anchor.

Full Russian-language practitioner breakdown of third-party indexing mechanics and billing models: [LifePosition — Индексаторы ссылок в 2026 году](https://lifeposition.ru/seo/9625-indexatori-backlinkov.html).

## Repository Contents

- `data/platform-crawlability-audit-2026-11.csv` — Aggregated host-level crawlability audit across 110 public web platforms (388 live observations; zero private URLs, zero credentials, zero PII).
- `data/backlink-preflight-taxonomy-2026.json` — Formal 5-class failure taxonomy (`CLASS_A` through `CLASS_E`) separating technical blocks from pure crawl-discovery lag.
- `data/cis-2026-unavailable-services-registry.csv` — Verified registry of 17 payment rails, survey platforms, push networks, crypto exchanges, and SaaS affiliate programs closed or unavailable for RU/CIS payouts as of November 2026.
- `scripts/preflight_check.py` — Standalone Python 3.10+ CLI (zero external dependencies) implementing RFC 9309 `robots.txt` evaluation, multi-header `X-Robots-Tag` parsing, `canonical` mismatch checks, and HTML `<a href>` + `rel` extraction.

## Quick Start

Check a list of external donor URLs before submitting them to any indexing workflow:

```bash
python scripts/preflight_check.py donor_urls.txt --target example.com
python scripts/preflight_check.py --url https://example.org/post --target example.com --json
```

## Standards & References

- IETF RFC 9309 — Robots Exclusion Protocol: https://www.rfc-editor.org/rfc/rfc9309.html
- Google Search Central — Robots Meta Tag and `X-Robots-Tag` Specifications: https://developers.google.com/search/docs/crawling-indexing/robots-meta-tag
- LifePosition Editorial Methodology & Disclosure: https://lifeposition.ru/o-proekte.html
- LifePosition Backlink Indexing Mechanics Guide (RU): https://lifeposition.ru/seo/9625-indexatori-backlinkov.html
- LifePosition Virtual SMS-Activator Reliability & Blacklist Guide (RU): https://lifeposition.ru/biznes/6888-top-12-luchshih-sms-aktivatorov.html

## License

- Code (`scripts/`): MIT License
- Datasets (`data/`): CC BY 4.0 (attribution to LifePosition Editorial)
