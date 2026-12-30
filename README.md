# Trimedha for EDS

**Three intelligences, one block.** You set the requirement, your team's code sets the rules, and AI drafts the block.

Trimedha turns a requirement, a Figma frame or a screenshot into an AEM Edge Delivery Services block that fits an existing project, and checks it before you see it.

1. **Scan** the project: blocks, variants, CSS variables, helper functions, `AGENTS.md`.
2. **Plan**: reuse a block, extend one with a variant, or create a new one. The content model is shown as the table an author would fill in, and nothing is written until you approve it.
3. **Write** the JavaScript, CSS and sample content.
4. **Check** the draft. Failures go back to the model, up to three drafts.
5. **Preview and save** into `blocks/<name>/`. It never commits.

![The content model step, shown in demo mode](docs/content-model.png)

## Why "Trimedha"

From the Sanskrit *tri* (three) and *medhā* (intelligence). A coined name for how the tool works:

| Intelligence | Who | What it does |
|---|---|---|
| First | You | Write the requirement and approve the plan |
| Second | Your team | Existing blocks, CSS variables and `AGENTS.md` set the rules |
| Third | AI | Drafts the block, then has its work checked |

## Status

Early version. The flow is tested in demo mode and with stand-ins for Figma and the AI models. Results with real models have not been measured yet.

## Run it

Needs Python 3.10+ and Node.js.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
playwright install chromium
cp .env.example .env
python -m uvicorn app.main:app --port 8100
```

Open http://127.0.0.1:8100. For a project to try it on:

```bash
git clone https://github.com/adobe/aem-boilerplate.git
cd aem-boilerplate && npm install
```

`npm install` turns on the ESLint and Stylelint checks. Checks that cannot run are shown as "Not run", never as passed.

## Choose a model

Set `LLM_PROVIDER` in `.env`, then restart.

| Value | What it does |
|---|---|
| `demo` | Always returns the same accordion. For trying the flow. The first draft has a deliberate CSS mistake, so you can see the repair step |
| `ollama` | Uses a local model, set in `OLLAMA_MODEL` |
| `anthropic` | Uses the Claude API. Your requirement and parts of the project's code are sent to Anthropic |

## Check the blocks you already have

Scan a project and choose **Check these blocks**. This needs no AI model and changes nothing.

![Results of a block check](docs/block-check.png)

| Check | The problem it finds |
|---|---|
| Survives real author content | `decorate()` throws when a field is empty, when a new block has no items yet, or when a cell is missing. Names the field that causes it |
| Shows everything the author typed | Text that the code silently drops |
| Stays editable in Universal Editor | Rows and images replaced without `moveInstrumentation`, so they lose their link to the editor |
| Set up correctly for Universal Editor | Block missing from the add menu, `npm run build:json` forgotten, a template name that loads another folder, missing models or filters, multi-value fields that are switched off |
| Does not jump when images load | Missing space for images |
| Light enough for a fast page | Heavy code and requests to other sites |

In Universal Editor projects, the test content is built from the block's own component model, following Adobe's [content modeling rules](https://www.aem.live/developer/component-model-definitions). In document projects, paste sample content for the block. New drafts go through the same checks, and crashes go back to the model.

Adobe's [`eslint-plugin-xwalk`](https://github.com/adobe-rnd/eslint-plugin-xwalk) already checks field names and cell counts in the model files. Use it too. Trimedha checks what happens when the block runs.

## Inputs

| Input | How it works |
|---|---|
| Text | Describe a new block |
| Figma link | Select the frame, then Copy link to selection. Reads the picture plus exact text, colors, sizes and spacing, and matches colors to your CSS variables |
| Screenshot | Upload or paste up to three, for example desktop and mobile. Sizes are estimated |
| User story on an existing block | Pick the block under "Start from". You see the effect on existing pages before approving, and a diff before saving |

Designs can be combined with either kind of request. They need a model that reads images: Claude, or an Ollama vision model such as `qwen3-vl:8b`.

**Figma setup:** create a personal access token with read access to file content and set `FIGMA_TOKEN` in `.env`. View and Collab seats get only a few file reads a month, and each frame uses two. Frames are therefore saved in `.design-cache/` and reused until you choose "Load again".

Designs are sent to the model you configure. Check that you may share client designs before using a hosted model.

## Checks

JavaScript syntax, default export, allowed imports that really exist, CSS scoping, unsafe DOM calls, sample content against the approved model, ESLint, Stylelint, and a real browser at 375px and 1280px (crashes, freezes, sideways scrolling, missing alt text, unnamed links and buttons). When changing a block: existing variants are still there, and old problems are reported separately from new ones.

## Design decisions

- **No vector search.** A block library is small enough to list in full, and a full list cannot miss an existing block.
- **Rules outside the model.** Anything a program can verify is verified by a program.
- **Generated code is untrusted.** Previews are sandboxed, with no access to the API or other sites. The API only answers its own page, and saving only writes two files in one block folder.

## Limits

- The preview does not run `scripts/scripts.js`, so auto-blocks and automatic button styling are missing.
- Nothing measures how closely a block matches its design. The "Compare with design" view is for you to judge.
- Drafts for Universal Editor projects do not include the `_block.json` model yet.
- Blocks that need live data, and models with multi-value fields, are reported as "Not run".
- The editor check looks for the attributes Universal Editor relies on. It does not open Universal Editor itself.
- `header`, `footer`, `fragment` and `widget` cannot be changed, because they load other pages.
- The effect on existing pages is the model's judgement, not a test against your real pages.
- The browser check does not click through the block or run a full accessibility audit.
- The checks run the project's own ESLint and Stylelint config, so only open projects you trust.
- Local, single-user tool. Do not host it publicly.

## Tests

```bash
python -m pytest
```

## Layout

```text
app/scanner.py     reads the project
app/generator.py   prompts, plan cleaning, draft and repair loop
app/validator.py   all checks
app/doctor.py      checks for existing blocks and their models
app/stress.py      runs a block with difficult content
app/preview.py     sandboxed preview page
app/design.py      screenshots and Figma frames
app/llm.py         Ollama and Claude API
app/main.py        FastAPI routes
rules/eds-rules.md rules given to the model; edit to match your team
ui/                plain HTML, CSS and JavaScript
```

Trimedha is an independent project. It is not affiliated with or endorsed by Adobe or Figma.
