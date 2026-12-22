class Refused(Exception):
    """A request that the rules do not allow. The message is safe to show to the agent."""


class OdooRefused(Exception):
    """Odoo answered with an error, so nothing was saved."""


class OdooUnclear(Exception):
    """No answer from Odoo. The request may or may not have arrived."""
