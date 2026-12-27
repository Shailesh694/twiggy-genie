from fastapi import FastAPI

from backend.app.api.routes.health import router as health_router
from backend.app.api.routes.auth import router as auth_router
from backend.app.api.routes.profile import router as profile_router
from backend.app.api.routes.evaluation import router as evaluation_router
from backend.app.api.routes.restaurants import router as restaurants_router
from backend.app.api.routes.menu import router as menu_router
from backend.app.api.routes.cart import router as cart_router
from backend.app.api.routes.orders import router as orders_router
from backend.app.mcp.server import mcp_http_app


app = FastAPI(
    lifespan=mcp_http_app.lifespan,
    title="Twiggy Genie API",
    description="Backend API for the Twiggy Genie food ordering assistant.",
    version="0.1.0",
)


@app.get("/", tags=["System"])
async def root() -> dict[str, str]:
    return {
        "service": "twiggy-genie-api",
        "message": "Twiggy Genie API is running",
    }


app.include_router(health_router)
app.include_router(auth_router)
app.include_router(profile_router)
app.include_router(evaluation_router)
app.include_router(restaurants_router)
app.include_router(menu_router)
app.include_router(cart_router)
app.include_router(orders_router)

app.mount("/mcp", mcp_http_app)
