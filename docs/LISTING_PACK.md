# Listing pack: `ledger-extract` in the Claude plugin directory

What the submission needs, the evidence for each checklist item, and a draft answer for each
step of the developer portal. The founder submits; nothing here is submitted for them.

Prepared 2026-12-16 for release 0.2.3, from the directory's
[submission steps](https://claude.com/docs/plugins/submit),
[pre-submission checklist](https://claude.com/docs/plugins/pre-submission-checklist),
[publishing page](https://claude.com/docs/directory/publish) and
[submission status page](https://claude.com/docs/directory/submission-status). These pages
can change; read them again before submitting.

## Founder hand-off

The repository side is done (below). What is left happens in the
[developer portal](https://claude.ai/directory/manage), and only you can do it.

**You need** a paid Claude plan (Pro, Max, Ultra, Team or Enterprise; on Team or Enterprise,
an Owner submits) and the `saademad200` GitHub account connected on claude.ai. The listing
belongs to the account or organisation you submit from.

**The steps, in order:**

1. Select **Submit new**, then **Plugin bundle**.
2. **Source.** In **Repository**, paste
   `https://github.com/saademad200/ledger-document-extraction/tree/stable/plugin`. The portal
   fills in **Plugin path** and **Branch or tag** from that link; check that they read
   `plugin` and `stable`, then select **Validate**. The repository and folder can't be
   changed after you submit. If Validate reports a blocking finding, stop there: the
   directory reads `stable`, so the fix goes out as a patch release.
3. **Listing details.** Nothing to type: it shows the name and description from `plugin.json`
   and the README. Check that the demo image shows.
4. **Data handling.** Use the draft answers below, and give your own answer on under-18.
5. **Compliance.** Enter your contact email, then read and select the four acknowledgements.
   **Auto-publish passing versions** is your choice; with it off, a version that passes
   waits for you to select **Publish**.
6. **Review and submit.** Under **How new versions reach the directory**, the default,
   **GitHub push webhook**, needs GitHub admin access on the repository to set up.
   **Scheduled check only** needs no setup, and **Check for new commits** forces a scan after
   a release. Then select **Submit for review**.
7. **After.** Review time isn't fixed. Only **Published** means people can install the plugin;
   **Approved** does not. To reach Anthropic about the submission, use **Get help** or
   **Contact Anthropic** in the plugin's menu, or email directory@anthropic.com, "where
   replies can be delayed".

**The three answers only you can give:**

- **Under 18:** whether the plugin is intended for people under 18.
- **Contact email:** an address where Anthropic can reach you about the submission. It is not
  recorded in this repository.
- **The four acknowledgements:** their text is on none of the directory pages read for this
  pack (submit, publish, submission status). Read each one in the portal before you select it.

## Done on the repository side

Checked 2026-12-16:

1. Release 0.2.3 is merged into `main` (3a1152f), and its release check passed.
2. `stable` is at `v0.2.3` (3a1152f).
3. Each link in `plugin.json`, read from `stable`, answers HTTP 200:
   - <https://github.com/saademad200/ledger-document-extraction/tree/stable/plugin>
   - <https://github.com/saademad200/ledger-document-extraction/blob/stable/plugin/README.md>
   - <https://github.com/saademad200/ledger-document-extraction/blob/stable/plugin/PRIVACY.md>
   - <https://github.com/saademad200/ledger-document-extraction/issues>

   The eight links from the plugin's README and privacy page to the rest of the repository
   also answer HTTP 200: the two live-check reports, `scripts/check_cli_isolation.py`
   (linked from both), `src/ledger/backends.py` at lines 570–582 and at line 357, the front
   page and the issues page. On `stable`, those lines of `backends.py` hold what the privacy
   page cites.
4. `claude plugin validate ./plugin --profile directory` passes on 2.1.348. It notes that "the
   directory also runs a safety scan and a policy review that this command does not".
5. The plugin folder on `stable` holds 26 files, none of them a disallowed type. The largest
   that is not an image is 69,912 bytes; the demo image is 391,343 bytes.

The icon is final. The validator says it "may become the listing icon only once: the first
time the plugin is saved or submitted in the developer portal". None of the directory pages
read for this pack mentions it.

## What the directory reads

- `plugin/.claude-plugin/plugin.json`: `name`, `displayName`, `description`, `version`,
  `author`, `homepage`, `repository`, `license`, `keywords`, `icon`, `documentationUrl`,
  `supportUrl` and `privacyPolicyUrl`. There is no `termsOfServiceUrl`: Ledger has no terms
  beyond its MIT licence.
- `plugin/README.md`, the listing's text.
- `plugin/.claude-plugin/icon.png`, 1024 × 1024 px, 17,194 bytes.
- `.claude-plugin/marketplace.json`, which installs the plugin from `plugin/` on `stable`.

## The pre-submission checklist

| Item | Holds? | Evidence |
|---|---|---|
| A README of at least 40 words | Yes | `plugin/README.md`, 1,148 words. |
| A licence | Yes | `plugin/LICENSE` (MIT) and `"license": "MIT"` in `plugin.json`. |
| No file over 256 KiB, images aside | Yes | The largest is `server/requirements.lock`, 69,912 bytes. |
| Packages pinned | Yes | The wheel by SHA-256 in `server/install.json`; each dependency by hash in `server/requirements.lock`, installed with `--require-hashes`. |
| Don't read a credential already set in the user's environment | Yes | Nothing on the plugin's path reads `ANTHROPIC_API_KEY`: `extract_document` runs Ledger's default `claude_cli` backend, and each call gets only the variables on `CLI_ENV_ALLOWLIST` (`src/ledger/backends.py`, line 357), which leaves it out. The `claude` CLI signs in as it always does. |
| Keep launchers and package installs out of each script a hook or MCP server runs | Yes | The server is standard library only and installs nothing when it starts. It installs only when `ledger_install` is called, which `/ledger-setup` offers and asks before running. |
| Start each local MCP server by running a file in the plugin with plain arguments | Yes | `.mcp.json`: `python3 ${CLAUDE_PLUGIN_ROOT}/server/ledger_mcp.py`. |
| `allowed-tools` limited to Read, Grep, Glob and LS | Yes | No command or skill declares `allowed-tools`. |
| The README describes everything the plugin runs, sends or fetches | Yes | `plugin/README.md`, "How a document is read" and "Your data", and `plugin/PRIVACY.md`. |
| `claude plugin eval` | Not runnable | On 2.1.348 it runs the cases in a plugin's `evals/` folder, and this plugin has none. Run on a copy of the plugin with `--trust-plugin --no-publish`, it printed "No eval cases found" and exited 1, before any model call. Nothing under `~/.claude` changed. A suite would be new work: `claude plugin eval init`. |

## Draft answers for the portal

**Data handling.** The portal asks "whether the plugin reads or stores personal data, whether
it sends data to services other than its declared connectors, how long it keeps data, and
whether it's intended for people under 18".

- *Personal data.* It reads only the documents the user asks it to read, and invoices and
  receipts can hold personal data. It stores the model's answers (the field values and the
  model's reasoning, which can quote names from the document) and the text OCR reads off
  photographed or scanned pages. Both stay in the plugin's data folder on the user's
  computer, owner-only.
- *Services.* The plugin declares no connectors. Each document goes to Anthropic through the
  user's own `claude` CLI, under the user's account. Setup downloads the Ledger wheel from
  this repository's GitHub release and its dependencies from PyPI. Nothing else is sent
  anywhere.
- *How long.* Cached entries are deleted when the plugin starts, once they are older than 7
  days; the `retention_days` setting changes this, and `/ledger-purge` deletes them at any
  time. With the `cache` setting off, no answer and no OCR text is kept.
- *Under 18.* [For the founder to answer.]

**Compliance.** A contact email and four acknowledgements, both for the founder (above).

**Listing details.** Read from `plugin.json` and the README, as above.

## Notes for the founder

- The plugin is published as Syed Saad Hasan Emad (`saademad200` on GitHub), under the MIT
  licence. Questions from users go to the repository's issues page.
- The listing makes these claims, each with its evidence in the repository:
  - three Tier 1 certificates (expected-error bounds, not guarantees), with no held-out test
    yet run under them;
  - line items on CORD receipts are not certified;
  - a field can go to review even when it is correct;
  - tested on Linux and on Claude Code 2.1.348 only.
- The marketplace install has not been tried. Every live check loaded the plugin with
  `--plugin-dir`, so that no plugin record under `~/.claude` changed.

## Not verified

- Whether the directory shows images in the README. The submission page says only the
  plugin folder is read and scanned, so the demo image is inside `plugin/`. Since 0.2.3 no
  link in `plugin/` leaves it: links to the rest of the repository are absolute and go
  through `stable`, and a test keeps them that way.
- That a marketplace install works with the `git-subdir` source pinned to `stable`.
  The docs list `url`, `path` and `ref` for that source, and `claude plugin validate
  --strict` accepts it on 2.1.348; no install has used it.
- Whether the directory has a category field. The docs read gave none;
  `marketplace.json` sets `"category": "productivity"`.
- The text of the four compliance acknowledgements, which none of the pages read gives.
- Whether the directory requires `termsOfServiceUrl`.
- Any Claude Code version but 2.1.348, and any platform but Linux.
