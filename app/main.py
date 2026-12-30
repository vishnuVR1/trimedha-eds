import difflib
import uuid
from collections import OrderedDict

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import config, design, doctor, generator, llm, preview, scanner

app = FastAPI(title="Trimedha")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
RUNS: OrderedDict[str, dict] = OrderedDict()


@app.middleware("http")
async def same_origin_only(request: Request, call_next):
    """This API reads and writes local files, so other websites must not be able to call it."""
    origin = request.headers.get("origin")
    if request.url.path.startswith("/api/") and origin and origin != f"http://{request.headers.get('host')}":
        return JSONResponse({"detail": "Requests from other sites are blocked."}, 403)
    return await call_next(request)


@app.exception_handler(scanner.ProjectError)
@app.exception_handler(design.DesignError)
async def project_error(_, err):
    return JSONResponse({"detail": str(err)}, 400)


@app.exception_handler(llm.ModelError)
async def model_error(_, err):
    return JSONResponse({"detail": str(err)}, 502)


class ProjectBody(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


class PlanBody(ProjectBody):
    requirement: str = Field(min_length=10, max_length=8000)
    previous: dict | None = None
    feedback: str = Field("", max_length=2000)
    target: str = Field("", max_length=60)
    design_ids: list[str] = Field([], max_length=3)


class ScreenshotBody(BaseModel):
    name: str = Field("", max_length=200)
    data: str = Field(max_length=6_000_000)


class FigmaBody(ProjectBody):
    url: str = Field(max_length=2000)
    refresh: bool = False


class GenerateBody(ProjectBody):
    requirement: str = Field(min_length=10, max_length=8000)
    plan: dict
    design_ids: list[str] = Field([], max_length=3)


class SaveBody(BaseModel):
    run_id: str
    replace: bool = False


@app.get("/api/health")
def health():
    return {"status": "ok", "provider": config.PROVIDER, "model": llm.label()}


@app.post("/api/scan")
def scan(body: ProjectBody):
    info = scanner.scan(scanner.open_project(body.path))
    info["editor"] = doctor.is_editor_project(scanner.open_project(body.path))
    info["has_rules"] = bool(info.pop("project_rules"))
    return info


class CheckBody(ProjectBody):
    block: str = Field(min_length=1, max_length=60)
    sample: str = Field("", max_length=50_000)


@app.post("/api/check")
async def check_block(body: CheckBody):
    return await doctor.examine(scanner.open_project(body.path), body.block, body.sample.strip())


def design_card(item: dict) -> dict:
    return {"id": item["id"], "name": item["name"], "source": item["source"], "cached": item.get("cached", False),
            "layers": item["spec"].count("\n") + 1 if item["spec"] else 0}


@app.post("/api/design/screenshot")
def add_screenshot(body: ScreenshotBody):
    return design_card(design.add_screenshot(body.name, body.data))


@app.post("/api/design/figma")
async def add_figma(body: FigmaBody):
    variables = scanner.scan(scanner.open_project(body.path))["variables"]
    return design_card(await design.add_figma(body.url, variables, body.refresh))


@app.get("/design/{design_id}")
def show_design(design_id: str):
    item = design.get([design_id])[0]
    return Response(item["data"], media_type=item["type"], headers={"X-Content-Type-Options": "nosniff"})


@app.post("/api/plan")
async def plan(body: PlanBody):
    return await generator.make_plan(scanner.open_project(body.path), body.requirement, body.previous, body.feedback,
                                     body.target, body.design_ids)


@app.post("/api/generate")
async def generate(body: GenerateBody):
    root = scanner.open_project(body.path)
    run = await generator.generate(root, body.requirement, body.plan, body.design_ids)
    run_id = uuid.uuid4().hex
    RUNS[run_id] = {"root": root, **run}
    while len(RUNS) > 20:
        RUNS.popitem(last=False)
    current = scanner.block_source(root, run["plan"]["name"])
    diff = "\n".join(
        line for kind in ("js", "css") if current[kind]
        for line in difflib.unified_diff(current[kind].splitlines(), run["files"][kind].splitlines(),
                                         f"current {kind}", f"draft {kind}", lineterm=""))
    return {"run_id": run_id, "diff": diff, **run}


@app.get("/preview/{run_id}/{path:path}")
def show_preview(run_id: str, path: str):
    run = RUNS.get(run_id)
    found = preview.resolve(run["root"], run["plan"], run["files"], path) if run else None
    if not found:
        raise HTTPException(404)
    return Response(found[0], media_type=found[1], headers=preview.headers())


@app.post("/api/save")
def save(body: SaveBody):
    run = RUNS.get(body.run_id)
    if not run:
        raise HTTPException(404, "This draft has expired. Generate it again.")
    name = run["plan"]["name"]
    folder = run["root"] / "blocks" / name
    if not folder.resolve().is_relative_to(run["root"]):
        raise HTTPException(400, "The block folder points outside the project.")
    targets = {folder / f"{name}.js": run["files"]["js"], folder / f"{name}.css": run["files"]["css"]}
    if any(t.exists() for t in targets) and not body.replace:
        raise HTTPException(409, f"blocks/{name} already exists. Confirm to replace its files.")
    folder.mkdir(parents=True, exist_ok=True)
    for target, text in targets.items():
        target.write_text(text, encoding="utf-8", newline="\n")
    return {"saved": [t.relative_to(run["root"]).as_posix() for t in targets]}


app.mount("/", StaticFiles(directory=config.ROOT / "ui", html=True))
