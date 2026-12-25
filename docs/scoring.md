# Scoring

`scan` and `pages` give a score from 0 to 100. Neither score predicts that an AI assistant will name or quote you. They count whether a site and its pages have the properties that make being read and quoted possible. The weights are judgment calls, and the evidence behind some of them is mixed (see [Evidence](#evidence)). Use `visibility` to measure whether a change moved anything.

## scan: readiness

`mentionscope scan` makes three requests per site (the homepage, `/llms.txt`, `/robots.txt`) and runs the checks below. Each failed check adds its weight to a gap score, capped at 100. The reported number is the readiness, `100 - gap`, so higher is better. A site that cannot be reached at all has readiness 0.

If the homepage answers 401, 403, 429 or 503 it is reported as a bot wall (`homepage_readable`, weight 40). The on-page checks are skipped, because the wall says nothing certain about the page, but `robots.txt` and `llms.txt` are still checked. A homepage larger than 5 MB is marked `truncated`: crawler access is scored, the page-content checks are not, since the part that was cut off might hold what they look for.

Because the weights add up to more than 100, a site can fail several checks and still keep a score, and the worst sites bottom out at 0.

### Access and files

| Check | Weight | What it looks at and why |
|---|---|---|
| `reachable` | 100 | The homepage could be fetched (any status below 400). Nothing else can be judged otherwise. |
| `homepage_readable` | 40 | Only appears for a bot wall (401, 403, 429, 503). Walls that turn away mentionscope's client often turn away AI crawlers too. |
| `llms_txt` | 20 | `/llms.txt` exists and is a real file, not an HTML page served at that address. It is a plain-text map of the site meant for language models. We include it because it is cheap and some AI-search guides recommend it. The weight is a judgment, and nothing in this repository shows that models read it. |
| `ai_bots_allowed` | 15 | `robots.txt` lets the 11 AI crawlers in: GPTBot, OAI-SearchBot, ChatGPT-User, PerplexityBot, ClaudeBot, Claude-Web, Google-Extended, CCBot, anthropic-ai, Applebot-Extended and Bytespider. The file is parsed by the RFC 9309 rules (grouped `User-agent` lines, `User-agent: *` fallback, `Allow` and `Disallow` precedence, `*` and `$` patterns). A crawler blocked only through `User-agent: *` counts as blocked, and the detail says so. |
| `search_bots_allowed` | 15 | `robots.txt` lets Googlebot and Bingbot in. Google's AI Overviews come from Google's index and ChatGPT search leans on Bing's, so blocking either hides a site from AI answers as well. |
| `sitemap_declared` | 4 | `robots.txt` has a `Sitemap:` line, so crawlers can find the pages. |
| `robots_txt` | 4 | Shown instead of the three checks above when there is no real `robots.txt` (a 404, or an HTML page served at that address). |

### Structured data

These need JSON-LD on the homepage. `schema_present` is always checked; the other four only when at least one block exists.

| Check | Weight | What it looks at and why |
|---|---|---|
| `schema_present` | 25 | At least one JSON-LD block. Structured data is the clearest machine-readable statement of what a page is. |
| `schema_specific` | 12 | The types go beyond generic ones (WebSite, Organization, WebPage, BreadcrumbList, SearchAction, ImageObject, ListItem). |
| `schema_entity` | 8 | A business entity is declared: Organization, Person, LocalBusiness or one of the common subtypes (Plumber, Dentist, Restaurant, Hotel and others). |
| `schema_answerable` | 6 | Answer-type markup: FAQPage, HowTo, Article, BlogPosting, NewsArticle, Product, Service or QAPage. |
| `entity_sameas` | 5 | The markup has `sameAs` links that tie the entity to its profiles elsewhere. |

### Page basics

Skipped for a bot wall and for a truncated homepage.

| Check | Weight | What it looks at and why |
|---|---|---|
| `server_rendered` | 15 | The raw HTML has at least 600 characters of visible text. A page that is an empty JavaScript shell looks blank to a crawler that does not run scripts. Reported as failed when the text is short and the page looks like an app shell. |
| `content_depth` | 6 | Used instead of `server_rendered` when the text is short but the page is not an app shell: little to quote. |
| `title` | 8 | A `<title>` of at least 4 characters that is not a placeholder such as "Home" or "Untitled". |
| `meta_description` | 6 | A description of at least 50 characters. |
| `h1` | 6 | The page has an H1. |
| `canonical` | 3 | A canonical link, so duplicate URLs resolve to one. |
| `html_lang` | 2 | The `lang` attribute on `<html>`. |
| `open_graph` | 2 | An `og:title` tag. |
| `freshness_signal` | 2 | A last-updated date: `dateModified`, a `<time datetime>`, an `article:modified_time` or `og:updated_time` meta tag, or a visible "Last updated" line. |

## pages: citability

`mentionscope pages` finds up to `--limit` pages (1 to 50) from the sitemap, or from homepage links when no sitemap is usable, spreads the pick across the site's sections, and scores each page from raw HTML, which is what a crawler without JavaScript sees. The 11 checks below sum to 100. A page that is read in full gets a score; a page larger than 5 MB is listed as not scored.

Content is measured from the main content of the page: inside `<main>` or `<article>` when present, otherwise the body without navigation, header, footer, sidebars and cookie banners.

| Check | Weight | Passes when | Why |
|---|---|---|---|
| `answer_first` | 15 | The first real paragraph has 20 to 80 words. | An answer engine can lift a direct answer without reading further. |
| `date_signal` | 15 | A published or updated date a machine or reader can find: `datePublished` or `dateModified` in JSON-LD, a `<time datetime>`, an article date meta tag, or a visible "last updated" line. | Freshness helped in the field study cited below. |
| `question_headings` | 12 | At least one H2 or H3 is phrased as a question (ends in `?`, or starts with how, what, why, which, when, who, can, does, is, are, or the Turkish equivalents). | Headings that match what buyers type are easy to match to a query. |
| `depth` | 10 | At least 300 words of main content. | Very short pages leave little to quote. |
| `outbound_citations` | 10 | At least one link in the content to another site, social networks excluded. | Sources behind claims. |
| `author_signal` | 8 | An author in JSON-LD, `rel=author`, `itemprop=author`, a meta author tag or a byline class. | An accountable source. |
| `schema_type` | 8 | JSON-LD type FAQPage, Article, BlogPosting, NewsArticle, HowTo, Product, Service or QAPage. | Says what the page is. |
| `heading_structure` | 6 | Exactly one H1 and at least one H2. | Clear structure. |
| `lists_tables` | 6 | At least one list or table in the content. | Easy to lift as a unit. |
| `statistics` | 6 | At least 3 numbers with units, percentages, money or years, and at least 5 per 1,000 words. | Contested: see Evidence. |
| `quotations` | 4 | A `<blockquote>`, a `<q>`, or a quoted sentence followed by an attribution dash. | Contested: see Evidence. |

A page under 150 words is flagged thin and gets its own line in the fix list. The fix list sorts by weight times the number of pages failing each check, so the biggest win comes first and names the pages.

## Evidence

The code comments cite two sources, and they disagree.

- Aggarwal et al., "GEO: Generative Engine Optimization", KDD 2024, [arXiv:2311.09735](https://arxiv.org/abs/2311.09735). In a lab benchmark, adding quotations, statistics and cited sources raised a page's visibility in generative-engine answers by up to 40%.
- Cognova, [a study of 440 AI answers](https://cognovaai.com/insights/what-makes-ai-cite-a-page-a-study-of-440-ai-answers) (2026), of real ChatGPT, AI Overviews and Gemini answers. Statistics had no effect and quotations a slightly negative one. Freshness and question-style headings helped.
  The same study reports that formatting, tone, schema and llms.txt made little or no measurable difference, that question-style headings helped smaller sites only a little, and that the strongest signal it found was how many other sites linked to a page.

The weights lean on what both support (a direct answer, a date, question-style headings) and keep the contested checks small: statistics 6 and quotations 4. RFC 9309 defines the robots.txt parsing the access checks use.

The weights of `schema_present` (25) and `llms_txt` (20) are our judgment of what is in a site's control and what a crawler can read. They are not measured effects, and the field study above found no reliable effect for either. Keep that in mind when a score moves: a better score is not a forecast. Check with `visibility`.

A high score means a page is easy to quote. It does not mean the page will be quoted.
