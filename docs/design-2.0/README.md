# ODIRAG Design 2.0

Human-centered Intelligence

![ODIRAG public entrance in Chromium](Hero.png)

## Entry points

A signed-out visit to `/` opens `/overview`. Authenticated visits to `/` and default sign-ins still land on the dashboard. The brand mark links back to the public presentation. Opening a protected link goes through the same auth bootstrap, login redirect and expiry handling as before.

| Area | Paths | Behavior |
| --- | --- | --- |
| Identity | `/login`, `/settings` | Existing login, health and logout. Read the current account type, change table density for this visit and inspect the latest trace's model metadata. There is no model write API. |
| Retrieval | `/chat`, `/history` | Filter, submit, inspect citations and trace stages, send feedback. History searches up to 100 API-visible queries. Records are individual trace entries and may include shared activity. |
| Knowledge | `/sources`, `/source-discovery`, `/reviews` | Manage sources and connectivity, inspect candidate evidence and discovery events, review and approve. |
| Documents | `/documents`, `/documents/:id` | Keep filters, chunks, attachments, reviews and reindexing. Two or more snapshots enable comparison with proportional scroll sync. Highlights show lines present on only one side. Reordering and duplicate counts are ignored. |
| Jobs | `/crawl-tasks`, `/crawl-tasks/:id` | Submit, retry and cancel tasks, inspect stages, results and failed URLs. |
| Quality | `/evaluations`, `/experiments` | Run evaluations and experiments, inspect reports and comparisons. |
| Operations | `/`, `/monitoring`, `/activity` | Dashboard metrics, dependency health, alert actions, feedback conversion and trace inspection. |

Ctrl/Command + K opens commands. Arrow keys change the active result, Enter selects and Escape closes. Document search and question commands focus their input when already authenticated. Forms in a modal keep their own keyboard scope.

## Data boundaries

![Synthetic evidence walkthrough in Chromium](Evidence.png)

The public walkthrough uses the fictional 青屿市 policy in `frontend/src/components/story/sample.ts`. Dates, graph relationships, citations, candidate counts, budgets and stopping decisions are teaching examples. Nothing in the walkthrough calls search or changes retrieval settings. The architecture layers summarize [architecture](../../ARCHITECTURE.md). The dated metrics use [Gold run 16](../../EVALUATION.md) and disclose the failed quality gate and provider migration. No production re-evaluation was performed.

## Visual and interaction decisions

- [Anthropic](https://www.anthropic.com/) combines a compact navigation bar with a long editorial introduction. Its Inside Anthropic sequence draws a grid over clouds and opens a frame for the title. ODIRAG connects the wordmark and a moving field of elliptical sections, then shows data flowing along a single path.
- [Claude](https://claude.com/) and the [public sign-in screen](https://claude.ai/) separate the primary task from a large visual. The ODIRAG form and graphic share one screen at desktop widths. Smaller screens prioritize the form.
- [Claude Code](https://claude.com/product/claude-code) pairs a short introduction with an in-product demonstration. [Anthropic Engineering](https://www.anthropic.com/engineering) reuses geometric motifs through a lead story and an article grid. Here one question follows the reader from retrieval into evidence, policy versions and the graph.
- Tokens live in `frontend/src/styles/tokens.css`. The darker clay is used for functional text on warm light surfaces. Latin Newsreader normal and italic come from @fontsource/newsreader 5.3.1 under [SIL OFL 1.1](../../frontend/public/fonts/OFL.txt). Refresh the two WOFF2 files with their license together. Chinese text uses platform serif and sans families. No runtime dependency or external font host was added.
- CSS, SVG, Canvas and native dialogs reuse Vue and Lucide. At 960 × 820 or larger, scrolling advances the pipeline until manual selection. Reduced motion removes scroll sequencing, stops automatic drawing and retains direct controls. The artwork pauses outside the viewport and caps its device pixel ratio at two.

## Verification

Run from `frontend` with the Node version in CI.

```sh
npm ci
npx playwright install chromium
npm run lint
npm run type-check
npm test
npm run test:e2e
npm run build
```

The [browser suite](../../frontend/e2e/README.md) separates intercepted requests from live-stack tests. The visual comparison uses the pinned Linux Chromium canvas at a 390 px viewport with reduced motion. Inspect the diff before accepting a new baseline. The rest of the suite uses interaction and layout assertions across platforms.

For this change, a separate unmocked run used the repository's FastAPI app in test mode, isolated SQLite, memory cache and vector store, deterministic embedding and reranking, and extractive answers. The repository seed script created three demo documents. Two approved documents were indexed through the running API. The live test queried 软件企业研发投入支持措施. Redis and Qdrant probes show degraded status in this environment. External provider quality and production health are outside this check.

A local Chromium build sample at 1440 × 900 and 390 × 900 measured LCP of 872 ms and 836 ms and CLS of 0 and 0.021 respectively. In roughly 2.5 seconds the visible canvas painted 75 and 74 times, with zero redraws in each 550 ms offscreen sample. These single cold-page observations do not establish a field performance percentile.

Chromium screenshots and axe-core 4.14.1 checks covered 18 page states at 390, 820 and 1440 px, using the local demo stack. The WCAG 2 A/AA and 2.1 AA rule groups reported no violations in those 54 scans. The sweep included the initial and answered chat states. Automated checks cannot establish full WCAG conformance or cover every dialog, screen reader and user-generated document.

The three-width sweep used reduced motion for stable captures. A separate 320 px check with motion enabled exposed low contrast during scroll entry. The reveal now uses position alone, keeping text fully opaque throughout.
