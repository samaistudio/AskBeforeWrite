"""A very small Odoo 18 client over JSON-RPC, using an API key as the password."""

import httpx2

from .errors import OdooRefused, OdooUnclear


class Odoo:
    def __init__(self, url, database, login, key, timeout=20.0):
        self.database, self.login, self._key = database, login, key
        self._http = httpx2.Client(base_url=url, timeout=timeout)
        self._uid = None

    def _rpc(self, service, method, args):
        body = {"jsonrpc": "2.0", "method": "call", "id": 1,
                "params": {"service": service, "method": method, "args": args}}
        try:
            response = self._http.post("/jsonrpc", json=body)
            response.raise_for_status()
            answer = response.json()
        except httpx2.ConnectError as error:
            raise OdooRefused("Odoo cannot be reached") from error
        except (httpx2.HTTPError, ValueError) as error:
            raise OdooUnclear(f"No clear answer from Odoo ({type(error).__name__})") from error
        if "error" in answer:
            data = answer["error"].get("data") or {}
            raise OdooRefused(str(data.get("message") or "Odoo error").strip().split("\n")[0][:300])
        return answer.get("result")

    @property
    def uid(self):
        if not self._uid:
            self._uid = self._rpc("common", "authenticate", [self.database, self.login, self._key, {}])
            if not self._uid:
                raise OdooRefused(f"Odoo does not accept the login {self.login}")
        return self._uid

    def call(self, model, method, *args, **kwargs):
        return self._rpc("object", "execute_kw", [self.database, self.uid, self._key, model, method, list(args), kwargs])

    def version(self):
        return self._rpc("common", "version", [])["server_serie"]

    def may(self, model, operation):
        return bool(self.call(model, "check_access_rights", operation, raise_exception=False))
