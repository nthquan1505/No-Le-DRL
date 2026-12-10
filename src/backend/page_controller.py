"""Page view controller: `/` serves Login first, `/client` serves blank client page, `/admin` serves full Admin Console."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse

from src.model import get_current_user_optional, is_admin_authenticated
from src.frontend import VIEW_DIR, render_view

router = APIRouter(tags=["pages"])


@router.get("/")
def serve_root_login(request: Request):
    """Entrypoint: redirect active sessions to their role workspace, otherwise render Login page."""
    if is_admin_authenticated(request):
        return RedirectResponse(url="/admin", status_code=302)
    if get_current_user_optional(request) is not None:
        return RedirectResponse(url="/client", status_code=302)
    return render_view("login.html")


@router.get("/login")
@router.get("/signin")
@router.get("/register")
def serve_login_page():
    """Render the User Sign In / Sign Up & Admin Login page."""
    return render_view("login.html")


@router.get("/va")
def serve_va_page():
    """Render the Virtual Assistant (VA DRL) conversational HTML UI."""
    return render_view("va.html")


@router.get("/client")
def serve_client_root(request: Request):
    """Redirect `/client` to the default `/client/dashboard` page."""
    if get_current_user_optional(request) is None:
        return RedirectResponse(url="/login", status_code=302)
    return RedirectResponse(url="/client/dashboard", status_code=302)


@router.get("/client/dashboard")
@router.get("/client/feeds")
@router.get("/client/following")
@router.get("/client/hidden")
@router.get("/client/recommend")
@router.get("/client/plan")
@router.get("/client/calendar")
@router.get("/client/progress")
def serve_client_page(request: Request):
    """Render the Rèn luyện Student Dashboard, Feeds, or Progress page (requires active user session)."""
    if get_current_user_optional(request) is None:
        return RedirectResponse(url="/login", status_code=302)
    return render_view("client.html")


@router.get("/client.css", include_in_schema=False)
def serve_client_css():
    target = VIEW_DIR / "client.css"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="client.css not found")
    return FileResponse(target, media_type="text/css; charset=utf-8")


@router.get("/client.js", include_in_schema=False)
def serve_client_js():
    target = VIEW_DIR / "client.js"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="client.js not found")
    return FileResponse(target, media_type="application/javascript; charset=utf-8")


@router.get("/admin")
def serve_admin_page(request: Request):
    """Render the full Admin Console with all current functions (requires an active admin session)."""
    if not is_admin_authenticated(request):
        return RedirectResponse(url="/login", status_code=302)
    return render_view("admin.html")


@router.get("/admin.css", include_in_schema=False)
def serve_admin_css():
    target = VIEW_DIR / "admin.css"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="admin.css not found")
    return FileResponse(target, media_type="text/css; charset=utf-8")


@router.get("/admin.js", include_in_schema=False)
def serve_admin_js():
    target = VIEW_DIR / "admin.js"
    if not target.is_file():
        raise HTTPException(status_code=404, detail="admin.js not found")
    return FileResponse(target, media_type="application/javascript; charset=utf-8")


@router.get("/assets/pet/{filename}", include_in_schema=False)
def serve_pet_asset(filename: str):
    """Serve sliced virtual pet sprite frames and state manifest safely."""
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid asset filename")
    pet_dir = (VIEW_DIR / "assets" / "pet").resolve()
    target = (pet_dir / filename).resolve()
    if target.parent != pet_dir or not target.is_file():
        raise HTTPException(status_code=404, detail="Pet asset not found")
    media_type = "application/json; charset=utf-8" if filename.endswith(".json") else "image/png"
    return FileResponse(target, media_type=media_type)
