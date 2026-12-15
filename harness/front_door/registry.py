"""Factory tool registry. Handlers stay here when the transport changes.

Argument schemas name the fields from the factory contract and do not add types.
"""

import json

from harness.front_door.describe import describe
from harness.front_door.order_status import order_status_tool
from harness.front_door.submit_order import submit_order_tool

_NOT_IMPLEMENTED = "not implemented"


def _not_implemented(_arguments):
    return _NOT_IMPLEMENTED


def _object(properties):
    return {"type": "object", "properties": properties}


def _names(*names):
    return _object({name: {} for name in names})


_WORLD = _names("mcp_url", "factory_token", "app_token", "expires_at")

_SUBMIT_ORDER = _object(
    {
        "order_id": {},
        "run_id": {},
        "kind": {"enum": ["new_product", "change"]},
        "product_id": {},
        "client_name": {},
        "request_text": {},
        "world": _WORLD,
        "virtual_now": {},
        "model_gateway": {},
    }
)


class Registry(object):
    def __init__(self, tools):
        self.tools = tools
        self.handlers = {}
        for tool in tools:
            self.handlers[tool["name"]] = tool["handler"]

    def list_tools(self):
        listed = []
        for tool in self.tools:
            listed.append(
                {
                    "name": tool["name"],
                    "description": tool["description"],
                    "inputSchema": tool["inputSchema"],
                }
            )
        return listed

    def call(self, name, arguments):
        handler = self.handlers.get(name)
        if handler is None:
            return None
        if arguments is None:
            arguments = {}
        value = handler(arguments)
        if isinstance(value, dict):
            encoded = json.dumps(value, sort_keys=True, separators=(",", ":"))
            return {
                "content": [{"type": "text", "text": encoded}],
                "isError": False,
            }
        return {
            "content": [{"type": "text", "text": value}],
            "isError": True,
        }


def build_registry():
    """The four factory tools. No product-policy tool is registered."""
    return Registry(
        [
            {
                "name": "describe",
                "description": "Report this factory's contract identity.",
                "inputSchema": _object({}),
                "handler": describe,
            },
            {
                "name": "submit_order",
                "description": "Accept an order and return without building it.",
                "inputSchema": _SUBMIT_ORDER,
                "handler": submit_order_tool,
            },
            {
                "name": "order_status",
                "description": "Report the state of one order.",
                "inputSchema": _names("order_id"),
                "handler": order_status_tool,
            },
            {
                "name": "deliver",
                "description": "Deliver one request to the live product.",
                "inputSchema": _names(
                    "product_id", "request_id", "kind", "virtual_now", "payload"
                ),
                "handler": _not_implemented,
            },
        ]
    )
