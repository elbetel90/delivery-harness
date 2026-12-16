"""World MCP client and the factory/app token split.

One function attaches the token. Call sites pass factory or app.
The factory token is refused for a product checkout and for the deployed app.
"""


from harness.guiderails.hosts import assert_allowed

FACTORY_ONLY = (
    "ask_person",
    "mark_build_complete",
    "report_change_live",
    "practice_reset",
)

CHECKOUT = "checkout"
APP = "app"


class WorldError(ValueError):
    """A world call was refused before any network use."""


class WorldClient(object):
    def __init__(self, mcp_url, factory_token, app_token, transport):
        self._mcp_url = mcp_url
        self._factory_token = factory_token
        self._app_token = app_token
        self._transport = transport

    def call(self, tool, args, token_kind):
        """Call one world tool, or raise before the transport runs."""
        return self.call_at(self._mcp_url, tool, args, token_kind)

    def call_at(self, url, tool, args, token_kind, gateway_url=None):
        """Call url when it is the world host or the model gateway."""
        if not isinstance(self._mcp_url, str) or not self._mcp_url.startswith("https://"):
            raise WorldError("mcp_url must start with https://")
        assert_allowed(url, self._mcp_url, gateway_url)
        if token_kind == "app" and tool in FACTORY_ONLY:
            raise WorldError("app token cannot call " + tool)
        token = self._attached_token(token_kind)
        payload = args if isinstance(args, dict) else {}
        return self._transport(url, token, tool, payload)

    def release_token(self, token_kind, destination):
        """Return a token for a destination. Factory stays out of checkout and the app."""
        if destination in (CHECKOUT, APP) and token_kind == "factory":
            raise WorldError(
                "factory token must not enter a product checkout or the deployed app"
            )
        return self._attached_token(token_kind)

    def _attached_token(self, token_kind):
        if token_kind == "factory":
            return self._factory_token
        if token_kind == "app":
            return self._app_token
        raise WorldError("token kind must be factory or app")
