# Navigation contract

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > [Documentation](index.md) > Navigation contract
<!-- /yoke:breadcrumbs -->

Public source pages and their visual assets live under `docs/public`; the
installed engine carries the same bytes and the docs site publishes them. Getting started is the root
`index.md`; human-facing pages live under `guide/`, with technical references
linked beneath Command and technical reference. Yokepedia reads this corpus,
but publication and installation never import `docs/teaching`. The packaged corpus and web publication consume
the same recursive `nav.yaml`. Retired docs URLs have no redirects.

## Tree schema

```yaml
root:
  title: Yoke
  summary: Software delivery from direction through verified delivery.
  path: index.md
  children:
    - title: Documentation
      summary: Write and verify complete, concise teaching.
      path: documentation/index.md
```

The only top-level key is `root`. Each node has non-empty string `title`,
`summary` and `path`, plus an optional ordered `children` list. Unknown and
duplicate keys, anchors, aliases and `<<` merge keys refuse. A category with
children has an `index.md` basename; the root path is `index.md`. Each page has
one parent, and every page must appear in the complete tree.
A summary briefly describes the page to the reader, rather than instructing its author.

Paths are UTF-8 POSIX paths relative to the corpus root and end in `.md`.
Absolute paths, backslashes, empty, `.` or `..` segments, queries, fragments
and paths escaping the root refuse. In a source checkout the page must be
git-tracked (`git ls-files`); in a wheel snapshot, container or installed tree
it must be present under the root. Add new source pages to git before checking.

`load_navigation(root)` returns a frozen `NavNode(title, summary, path,
children)`, with children stored as a tuple. `iter_nodes` walks preorder;
`breadcrumbs(tree, path)` includes ancestors and the current node;
`immediate_children(tree, path)` preserves nav order. Unknown paths return an
empty list. Validation returns records with `code`, `target`, `detail` and
`repair`; loading an invalid tree raises `NavigationError` with those records.

## Routes and links

Strip `.md` and then terminal `/index` to derive a page route, prefixed by
`/docs`. Root `index.md` maps to `/docs`; `guide/index.md` maps to `/docs/guide`;
`guide/setup.md` maps to `/docs/guide/setup`. No route has a trailing slash.
`guide.md` and `guide/index.md` collide and cannot coexist in the tree.

Resolve relative links from the **containing page**, normalize parent
segments and refuse escapes. Fragment-only links stay on that page; external
schemes and network URLs pass through. Preserve the query and fragment when
replacing the resolved Markdown path with its route: from `guide/setup.md`,
`../index.md?mode=local#what-yoke-is` becomes
`/docs?mode=local#what-yoke-is`. File targets must exist; Markdown fragments
must match a heading id exactly after one percent-decode, case-sensitive.

`links(markdown)` returns `MarkdownLink(target, text)` records, including image
targets and their alt text. `resolve_link(page, target)` returns
`ResolvedLink(path, query, fragment, external)`; `.target` reconstructs the
local URL or returns the original external URL. Escapes raise `ValueError`.

## Heading fragments

Parse CommonMark with `markdown-it-py`, ignoring fenced and indented code.
Use ATX and setext heading tokens. Visible inline text consists of text,
inline code, link labels and image alt text; drop markup and inline HTML.
Character references in text are decoded by the parser. Transform in order:

1. Normalize to Unicode NFC, then lowercase.
2. Remove characters except Unicode letters (`L*`), marks (`M*`), numbers
   (`N*`), hyphen, underscore and whitespace.
3. Collapse whitespace runs to `-`, trim `-`, and use `section` if empty.
4. Reserve every emitted id in document order. On collision append `-1`,
   `-2`, and so on to the base until the candidate is unused.

`Setup & Run` becomes `setup-run`; its duplicate becomes `setup-run-1`;
a later literal `Setup Run-1` becomes `setup-run-1-1`. `Café` retains `é`;
an empty heading becomes `section`. Explicit HTML heading ids refuse with
`HTML_HEADING_ID`; use Markdown headings and the derived ids.

Shared producer/consumer cases live at
`runtime/api/domain/fixtures/documentation_conformance.json` (Yoke source repo only):
`headings` holds
`{markdown, expected_ids}`, `routes` holds `{path, route}`, and `links` holds
`{page, target, resolved}`. Each `resolved` object has `path`, `query`,
`fragment` and `external`. A consumer runs these cases against the same full
candidate commit it builds, including encoded fragments through route conversion.

## Derived blocks

`documentation_render write` places a breadcrumb block directly under the H1
on every non-root page, using ancestor titles linked by relative paths,
` > ` separators and the current title last:

```markdown
<!-- yoke:breadcrumbs -->
[Yoke](../index.md) > Documentation
<!-- /yoke:breadcrumbs -->
```

At each category's end, a contents block lists every immediate child in nav
order as `- [title](relative path) — summary`, between `<!-- yoke:contents -->`
and `<!-- /yoke:contents -->`. These blocks are derived; edit the tree and
rerun `write`. Writes use atomic replacement under the session's work authority.

## Candidate identity

For a source checkout, resolve `git rev-parse HEAD` to a full 40-character
lowercase commit and verify it as a commit. The served checkout must be clean
and its HEAD must equal the declared candidate. An installed corpus receipt
must record the same `source_build` and the release as `source_engine_release`.
A bundle rendered from the packaged wheel tree records the installed wheel's
loaded build commit (`YOKE_BUILD_SHA`, baked into the server image) as
`source_build`, only when it is a full 40-character lowercase commit. A custom
`YOKE_SERVER_TREE_ROOT` or unknown build records no `source_build`.
Never infer corpus identity from ambient package metadata, a wheel filename's
version or an older corpus on the machine.

For a wheel route, read `migration-history-record.json` and
`migration-history.json` beside the wheel. Authenticate the manifest SHA and
the wheel SHA and filename against that record; use `artifact.source_commit`
and `artifact.engine_version` as identity. Missing, malformed or mismatched
release evidence refuses with `CANDIDATE_IDENTITY_MISMATCH`; repair by rebuilding
from the declared full candidate commit with its matching release evidence.

## Allowed corpus files

Yoke source repo only: `packages/yoke-core/src/yoke_core/ui/contracts/docs-corpus-files.json`
owns the shared file allowlist (`schemaVersion: 1`): `allowedPathPattern` is matched
against the whole relative path, and `identityFiles` adds literal root names.
The corpus accepts Markdown (`*.md`), `nav.yaml`, assets matching
`assets/[a-z0-9/._-]+.(css|svg|html)`, and the root identity files
`materialization.json` and `yoke-docs-build-evidence.json`. Symlinks and all
other files refuse with `DOCS_CORPUS_UNEXPECTED_FILE`; remove them from
`docs/public`. The wheel build and bundle assembly enforce this before reading
files.
A missing or malformed contract refuses with `DOCS_CORPUS_RULE_MISSING`;
restore the contract from the matching yoke-core release.

## Consumer build evidence

The consumer writes one UTF-8 JSON file named `yoke-docs-build-evidence.json`
at the root of its build output. Platform publishes it with its build/release
evidence. It is an object with exactly three string keys:

- `consumer`: the consumer's stable name, for example `platform-docs`.
- `source_commit`: the full 40-character lowercase Yoke commit the corpus was
  materialized from (`git rev-parse HEAD` of that checkout).
- `built_at`: a UTC instant in RFC 3339 format with `Z`.

Unknown or missing keys, other types or an abbreviated commit make the
evidence malformed. Yoke verifies it with:

```text
python3 -m yoke_core.domain.install_bundle_docs_validation verify-candidate --root <yoke checkout> --commit <sha> --consumer-evidence <path>
```

`CONSUMER_PROOF_MISSING` means the file is absent, unreadable, malformed or its
`source_commit` differs from the declared commit. Repair: rebuild the consumer
from the declared full commit and supply its evidence.

`CANDIDATE_IDENTITY_MISMATCH` means the declared commit is not a full resolvable
commit, checkout HEAD differs, the served tree is dirty, installed receipt
`source_build` differs, or published bytes differ. Repair: rebuild from the
declared full candidate commit. For a dirty served tree the target lists the
changed paths and the repair is: commit or discard the listed changes and
rebuild from the declared full candidate commit.

## Named navigation refusals

Each checker prints `CODE target: detail. Repair: ...` and exits 1 for any
refusal. `NAV_SCHEMA`, `NAV_UNKNOWN_KEY`, `NAV_ALIAS` and `NAV_EMPTY_VALUE`
require correcting the node fields. `NAV_PATH_INVALID`, `NAV_PATH_ESCAPES`
and `NAV_PATH_MISSING` require a valid tracked or materialized in-root page.
`NAV_DUPLICATE_PAGE` and `NAV_CYCLE` require one acyclic parent per page.
`NAV_CATEGORY_NOT_INDEX` requires a category index; `NAV_ROUTE_COLLISION`
requires distinct routes; `UNLISTED_PAGE` requires adding the page to the tree.
Link checks name `LINK_ESCAPES`, `LINK_TARGET_MISSING` or
`LINK_FRAGMENT_MISSING` and teach the specific correction. `STALE_NAV_BLOCK`
requires rerunning `documentation_render write`; `LINE_LIMIT` requires a
coherent topic split. Successful checks print their page count.

## Public visual assets

Getting started uses `<!-- yoke:visual NAME -->` markers for explanatory
illustrations in `assets/visuals/NAME.html`. The files are passive HTML with
local SVG images; scripts and event-handler attributes are not part of this
asset format. Public styles live beside the SVGs under `assets/`. The website
publishes these assets with the same documentation corpus as the Markdown.

Essential instructions stay in Markdown. The site enhances the installation
command and dashboard-access text with copy controls, and presents standalone
`More on Title` links as article tiles. Installed readers retain the complete
instructions and ordinary links without requiring the visual renderer.

Edit public Markdown and assets at their owning paths. Yokepedia's Getting
started view reads them; it does not maintain another version of the page.
