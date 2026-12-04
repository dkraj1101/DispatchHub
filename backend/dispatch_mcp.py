"""Local MCP server exposing dispatcher-authorized, read-only operations."""
from datetime import date
import os

from mcp.server.fastmcp import FastMCP

from service_client import dispatcher_request

mcp = FastMCP("DispatchHub")


def authorization():
    token = os.getenv("DISPATCHHUB_ACCESS_TOKEN", "").strip()
    if not token:
        raise ValueError("Set DISPATCHHUB_ACCESS_TOKEN to a dispatcher access token.")
    return f"Bearer {token}"


@mcp.tool()
def daily_operational_counts(service_date: date) -> dict:
    """Return route status counts and wave utilization for one service date."""
    return dispatcher_request(f"/assistant/report/{service_date}", authorization())


@mcp.tool()
def eligible_driver_waves(route_id: int) -> list[dict]:
    """List eligible driver and wave pairs for an unassigned route."""
    if route_id < 1:
        raise ValueError("Route ID must be positive.")
    return dispatcher_request(f"/assistant/recommend/{route_id}", authorization())


if __name__ == "__main__":
    mcp.run(transport="stdio")
