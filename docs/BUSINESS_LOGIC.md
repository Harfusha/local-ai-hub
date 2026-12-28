# Project business logic

Open **Knowledge** in Local AI Hub, select the registered project and query
`business logic`. The overview shows the current draft. Use the draft and
source page navigation to inspect additional claims and their citations.
`business logic search <term>` searches the indexed drafts.

Use **Export project business logic** in Knowledge to save the selected
project's current draft and source observations as a new Markdown file.
On compact screens the action is under **Search options**. Choose a new
destination and confirm it. Existing files are never replaced. Export reads
the configured index and does not start inference.

The Hub derives observations from indexed source, documents, scenarios and
supported schemas. Generated claims remain drafts for review. A matching
source citation establishes source freshness, and human review is still
needed to establish the intended business meaning. Check the coverage and
scan status before relying on a project-wide conclusion.

The project overview prioritizes current excerpts from different files that
share uncommon identifiers. These are retrieval hints for synthesis. The model
must cite the participating sources, and matching names alone do not establish
a business relationship. The overview remains a bounded draft. Browse source
pages and export the report to inspect evidence beyond its sample.

Generated drafts can also show **Source rule candidate** and **Source process
candidate** entries for current observations the draft did not cover. Use the
draft page navigation to read them and inspect their citations. When some
sources have changed, only claims and candidates backed by current sources
remain visible. Refresh or regenerate to assess the changed files.

Simple Python `match` process candidates show bounded literal or singleton
patterns, supported action branches and guards as ordered decision conditions.
A false pattern or guard continues to the next case; a guarded wildcard is
not an unconditional default. The extractor describes source text and never
executes guard expressions. Treat these graphs as cited static observations,
not proof that dynamic control flow or business meaning is complete.

On a Gherkin source page, **Static scenario step matches** shows matching
pytest-bdd or Cucumber JavaScript and TypeScript definitions. Follow **Next
step definitions** to scan further catalog batches. Links cover
bounded literal and supported parameter expressions and do not prove execution.

## Read a consolidated Markdown report

The exporter reads the existing preprocessing database and current project
files. It does not start inference or modify the index. Supply the registered
project directory and the Hub state directory's `preprocess.sqlite3`.

```powershell
python -m local_ai_hub.business_logic_export --root "C:\Projects\Example" --index-db "C:\HubState\preprocess.sqlite3" --output "C:\Reports\Example-business-logic.md"
```

Packaged installs expose the same entry point as `local-ai-hub-business-export`
with these same options.

Omit `--output` to stream UTF-8 Markdown to standard output. The output
directory must already exist. Existing files are never replaced. A report is
published only after the export finishes.

The report includes current cached synthesis and explicitly labeled source
observations, including uncovered observations alongside a draft. A separate
project index links the cited summary, rules, processes, entities and
relationships by file. It lists only sections actually present in the report.
The report also joins explicitly declared SQL foreign keys across files when
both table names resolve uniquely to current source declarations. Each link
includes the foreign-key and table locations. Ambiguous or stale declarations
are omitted from this cross-file view.
`CREATE VIEW ... AS SELECT` definitions also link explicit `FROM` and `JOIN`
references to uniquely declared tables or views in other files. The report lists
these separately with source citations. The parser supports top-level CTEs,
nested SELECTs, set branches and materialized views. Nested CTE scopes and
table-valued functions are excluded. CTE names are never treated as tables.
In Knowledge, select **Cross-file SQL relationships** to browse the same
kind of declared links with source citations. The interactive query checks
up to 256 indexed SQL files and 8 MiB of source within its time budget.
If it cannot verify the inventory, it reports the limit or unavailable source
and returns no links. The SQL parser supports a bounded subset of syntax.
Select **Cross-file Python calls** to browse direct calls to uniquely resolved
imported top-level functions. Each link cites the caller, import, call and
target. The Markdown report includes the same links. The scan is limited to
4,096 indexed Python files, 256 KiB per file, 64 MiB total and five seconds.
Test files, wildcard imports, ambiguous bindings and dynamic dispatch are
excluded. Files with syntax errors are counted and skipped. These links
describe source syntax and require domain review.
If source verification fails or a limit is reached, the query returns no links.
Select **Cross-file JavaScript and TypeScript calls** to browse explicit relative
ES module imports and direct calls to exported functions or public static class
methods, including local export aliases, default functions and up to three named
re-export hops. Each hop is cited. The report includes the same citations. The scan is limited to 4096
indexed files, 256 KiB per file, 64 MiB total and 15 seconds. Syntax errors are
counted and skipped. Ambiguous paths, type-only imports, dynamic dispatch,
package aliases, wildcard re-exports and CommonJS resolution are excluded.
Select **Cross-file C# calls** for explicit public static calls and calls on
explicitly typed instances of sealed classes or structs. The scan cites type,
method, namespace, using and receiver declarations where applicable. It excludes
ambiguous overloads, partial types, generic methods and unresolved dynamic dispatch.
It checks up to 4096 indexed files and 64 MiB within 15 seconds, with a
256 KiB per-file limit. Generic types and cross-file global using directives
remain outside the resolver.
Select **Cross-file Rust calls** for direct public free-function calls through
explicit external modules in conventional Cargo 2018, 2021 or 2024
targets. The scan follows explicit `crate`, `self` and `super` imports and
aliases. Private module access is limited to its declaring scope and descendants.
Cargo, module, import and function declarations are cited. Conditional
and attributed declarations, inline modules, methods, macros, custom target
paths and unresolved bindings are excluded. The same 4096-file, 64 MiB and
15-second limits apply.
Select **Cross-file Go calls** for direct calls to exported functions through
explicitly imported packages in the same indexed Go module, including calls
made from receiver-method bodies. Import paths must resolve beneath the nearest
enclosing `go.mod`; package directory, caller, callee, import and module
declaration are cited. Resolving calls to methods remains unsupported. Dot or
blank imports, dynamic dispatch, external modules and ambiguous exports are
excluded. Syntax errors are counted and skipped. The scan uses the same 4096-file, 64 MiB,
256 KiB-per-file and 15-second limits.
Select **Cross-file PHP static references**, or use the knowledge query
`business logic php calls`, for cross-file static method references from named
classes to uniquely indexed classes with explicitly public static method
definitions. Test paths are excluded from this production-source view. Only fully
qualified class names and direct namespace class
imports (including aliases) are resolved; caller, class, method, namespace,
import and call source locations are cited as applicable. Dynamic, relative,
instance, inherited and first-class callable references, ambiguous names,
and unmodeled class-import groups are not resolved. Unparsed eligible PHP
files or changed source invalidate the scan rather than suggesting uniqueness.
The same 4096-file, 64 MiB total, 256 KiB-per-file and 15-second limits apply.
These are literal source references, not verified PHP runtime/autoload
behavior or a complete business-flow analysis.
These scans reuse bounded, in-memory syntax observations keyed by language and
source content. Changed content is parsed again. Cache eviction can increase
scan time.
Project synthesis also receives bounded selections of verified Python call,
JavaScript/TypeScript call, C# call, Rust call, Go call, PHP static-reference,
SQL foreign-key and SQL view-reference groups. Existing project drafts gain
new PHP groups on an explicit refresh or normal new source generation; this
does not force a global draft regeneration. A generated claim using a group
must cite every excerpt in it.
Changed sources invalidate the claim on refresh.
The source appendix traverses supported production-source rules, process flows,
SQL tables and foreign-key relationships
beyond the draft's 64-item evidence window. The appendix can repeat observations
already represented in the draft. Citations use project-relative
paths and line numbers. Stale source evidence is excluded. The coverage
section counts indexed files and files with current evidence or synthesis.
Parser limits and files without evidence remain limitations. The appendix does
not infer behavior for unsupported syntax. Exporting does not certify complete
business semantics.

Source publication processes recognized observations beyond the file-card
preview for Python, SQL, Markdown, JSON Schema and Gherkin. Tree-sitter
languages use a larger supervised publication scan with explicit limits.
The preview remains bounded. Source size, parser limits and supported syntax
still limit analysis, and generated records require review. Publication uses
the existing project sharing and authorization settings.

Background publication checkpoints each file after at most 16 observations.
It resumes from the saved offset only while the indexed source digest matches.
Failed pages may be replayed, preserving existing reviewed records. The scan
reports the current file's processed observation count while work is pending.
