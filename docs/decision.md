# Decision: what to build, and why this version

Date: 22 December 2026

The question: how can a company let an AI agent touch its ERP without losing control?

## What already exists

I looked at Odoo MCP servers, general approval gates and the current MCP documentation (revision 2026-07-28). "Source" means I read the code or the full README. "Listing" means I only saw the shop listing or search excerpts of it, so treat those lines as less certain.

| Project | Permissions | Approval | Log | Seen |
| --- | --- | --- | --- | --- |
| [erpipe-org/mcp-odoo](https://github.com/erpipe-org/mcp-odoo), the most used open one | Odoo rights, method allowlist | Preview, validate, then `execute_approved_write`. The agent sends `confirm=true` itself. A confirmation form in the chat program is optional | Optional JSONL file | Source |
| [techniondigitalsolutions/odoo-mcp](https://github.com/techniondigitalsolutions/odoo-mcp) | Limits on models and fields | The agent gets a preview token and calls the apply tool with it. That a person said yes in between is a convention | SQLite journal, with rollback | Source |
| [elewa-git/odoo-mcp-server](https://github.com/elewa-git/odoo-mcp-server) | Block lists | Token plus `confirm=true` from the client | Not described | README |
| [parth-unjiya/odoo-mcp-gateway](https://github.com/parth-unjiya/odoo-mcp-gateway) | Detailed YAML rules for models and fields | None described | Structured log | README |
| [mcp_server_secure](https://apps.odoo.com/apps/modules/20.0/mcp_server_secure), 49 EUR | Strong: also stops guessing hidden fields through filters | Dry run, no second person described | Read-only log in Odoo | Listing |
| [open_mcp_server](https://apps.odoo.com/apps/modules/19.0/open_mcp_server), [mss_mcp_server](https://apps.odoo.com/apps/modules/20.0/mss_mcp_server), [byc_mcp_server](https://apps.odoo.com/apps/modules/20.0/byc_mcp_server), [odoo_mcp_security](https://apps.odoo.com/apps/modules/19.0/odoo_mcp_security) | Odoo rights | A real queue inside Odoo, some with a second person and a comparison of old and new values | In Odoo | Listing |
| [hibira-io/mcp-approval-gate](https://github.com/hibira-io/mcp-approval-gate) | Any MCP server | A second person on their phone, through a hosted service | At the service | README |
| [kaitbellahs/mcp-approval-gate](https://github.com/kaitbellahs/mcp-approval-gate) | Demo tools only | Separate terminal, no approve tool in MCP, one shared SQLite file | Hash chain | README |

So a queue, a second person, a comparison of values and a hash chain all exist already, partly for free. Another "approval gate for Odoo" would not be new. If a company runs Odoo 19 or 20 and is happy with an add-on inside Odoo, one of the modules above may be the better choice.

## What I found missing

1. **The key.** In the open projects whose code I read, the program that the agent talks to also holds an Odoo key that can write. The question before the write is a step in that program. The MCP documentation says plainly that a local server and its client [share one trust domain](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/local-server-security): an agent that can also run commands or read files can take the key and skip the step.
2. **Proof.** They say the agent cannot write. I did not find one that asks Odoo whether that is true.
3. **What the person sees.** The person sees a new value but not where it came from. A bank account typed by a colleague and one copied out of a hostile invoice look the same. That is the moment when an approval is supposed to help.

## Three versions

### Version 1: an Odoo add-on with an approval queue

The agent talks to Odoo, and an add-on stores each change until someone presses approve inside Odoo.

For it: people stay in the program they know, and Odoo already has users and rights.

Against it: it exists several times. The gate runs inside the system it guards, with full rights, so one mistake in the add-on is a mistake with full rights. It must be installed and upgraded with every Odoo version, and it cannot be used on Odoo Online, which does not take custom modules. The log sits in a database that the Odoo administrator can edit.

### Version 2: a general gate in front of any MCP server

A proxy lets reading calls pass and holds all others.

For it: works for every system, little code.

Against it: also exists many times. A general proxy sees a tool name and arguments. It does not know the value before the change, cannot tell whether the record changed meanwhile, and cannot say "at most 10 percent". The server behind it still holds the writing key. The person approves a piece of JSON.

### Version 3: a desk between the agent and Odoo, with two keys the agent never sees

The MCP server on the agent's side is a thin messenger. It has no Odoo login at all, only a token that can ask and propose. A separate program, the desk, holds two Odoo logins: one that can only read, and one that is used for a single purpose, running an approved proposal. People approve on the desk's own page with their own login. A check command asks Odoo itself what the two logins can do, and the desk does not start if the reading login can write. For each new value the page says whether it appears in a text the agent has just read, and where.

Against it: one more program to run. The people who approve need one more login. The separation is only as good as the place where the desk runs: on the same computer and under the same user account as an agent with a shell, it is weak. The hint about the source is a text comparison, and a rephrased value escapes it. It handles simple field changes and simple new records, not whole orders with lines, and not buttons such as "confirm".

## Choice

Version 3. It is the only one that changes who is able to write, instead of who is asked first. The two parts I did not find elsewhere, the proof from Odoo and the source of each value, are small enough to build and test properly.

## Smaller decisions

- **No confirmation form through MCP.** MCP has "elicitation", where the server asks the user through the chat program. Form answers pass through the client, and [the documentation](https://modelcontextprotocol.io/specification/2026-07-28/client/elicitation) says servers must not rely on what a client says about who the user is. The approver is also often another person than the one who is chatting.
- **One record per proposal.** A list of fifty changes gets one tired click. The number of waiting proposals is limited for the same reason.
- **The rules are checked again at approval**, because rules and records can change while a proposal waits.
- **Contents and log are separate.** The log keeps a fingerprint of each proposal, not the values. Old values can be erased, as data protection may require, and the chain still checks out.
- **No code runs in the approver's browser.** The pages are plain HTML, so text from an invoice has nothing to run in.
- **No posting, confirming or deleting.** These start other processes in Odoo such as e-mails and numbering. They stay with people.
