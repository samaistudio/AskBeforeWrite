"""Asks Odoo itself what the two logins can do, instead of trusting that they were set up well."""

from concurrent.futures import ThreadPoolExecutor

from .errors import OdooRefused

# Asked if the reading login may not see the list of all models.
WELL_KNOWN = """res.partner res.partner.bank res.users res.groups res.company res.currency ir.model.access ir.rule ir.config_parameter
ir.attachment ir.cron ir.actions.server mail.message mail.mail product.template product.product sale.order sale.order.line
purchase.order purchase.order.line account.move account.move.line account.payment account.journal account.account account.tax
stock.picking stock.quant hr.employee hr.contract crm.lead project.task calendar.event""".split()


def _can(odoo, model, operations):
    found = []
    for operation in operations:
        try:
            if odoo.may(model, operation):
                found.append(operation)
        except OdooRefused as error:
            if "exist" not in str(error):  # an app that is not installed is fine, anything else is not an answer
                raise
            return found
    return found


def _many(odoo, models, operations):
    _ = odoo.uid
    with ThreadPoolExecutor(4) as pool:
        answers = pool.map(lambda model: (model, _can(odoo, model, operations)), models)
        return {model: found for model, found in answers if found}


def examine(policy, reader, writer, complete=True, other_rights=True):
    """Returns (problems, notes). Problems stop the desk from starting."""
    problems, notes = [], []
    if reader.login == writer.login or reader.uid == writer.uid:
        problems.append("Reading and writing use the same Odoo login. Use two.")
    used = {kind.model for kind in policy.kinds.values()}
    models, every = sorted(used | set(WELL_KNOWN)), False
    changing = _many(reader, models, ("write", "create", "unlink"))
    if complete and not changing:  # one bad answer is enough, only a good result needs all models
        try:
            rows = reader.call("ir.model", "search_read", [["transient", "=", False]], fields=["model"])
            others = sorted({r["model"] for r in rows} - set(models))
            changing = _many(reader, others, ("write", "create", "unlink"))
            models, every = [r["model"] for r in rows], True
        except OdooRefused:
            notes.append("The reading login may not see the list of models, so only the well known ones were asked.")
    if changing:
        some = ", ".join(sorted(changing)[:8])
        problems.append(f"The reading login {reader.login} can change data, for example in {some}.")
    else:
        notes.append(f"Odoo says: the reading login can change nothing in {'all ' if every else ''}{len(models)} models asked.")
    for kind in policy.kinds.values():
        if kind.may_change and not writer.may(kind.model, "write"):
            problems.append(f"The writing login may not change {kind.model}, but the rules allow proposals for it.")
        if kind.may_create and not writer.may(kind.model, "create"):
            problems.append(f"The writing login may not create {kind.model}, but the rules allow proposals for it.")
    deleting = _many(writer, sorted(used), ("unlink",))
    if deleting:
        problems.append(f"The writing login can delete {', '.join(deleting)}. It never needs to.")
    rights = _many(writer, ["res.groups", "ir.model.access", "ir.rule", "ir.config_parameter"], ("write", "create"))
    if rights:
        problems.append("The writing login can change rights or settings in Odoo. Use a login that is not an administrator.")
    if complete and other_rights:
        extra = sorted(set(_many(writer, models, ("write",))) - {k.model for k in policy.kinds.values() if k.may_change})
        if extra:
            notes.append(f"The writing login could also change {len(extra)} other models, as every internal user can. The desk never does.")
    return problems, notes
