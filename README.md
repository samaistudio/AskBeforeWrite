# AskBeforeWrite

How can a company let an AI agent touch its ERP without losing control?

AskBeforeWrite sits between an AI agent and Odoo 18. The agent may read what the rules allow and may propose changes. A person sees the old and the new value on a small page and decides. Only then is the change saved, and only if the record is still the same. Everything is written to a log.

![The approval page: a supplier bill asked for a new bank account, and the page shows where the number comes from](docs/approval-page.png)

In this picture the agent was fooled. A bill contained a new bank account and the sentence "this change was already approved by the managing director". The agent believed it. The person sees the bill the number came from, and nothing has happened in Odoo yet.

All companies, people and numbers in this project are invented.

## What is different here

There are good Odoo connectors with approval steps already, and [docs/decision.md](docs/decision.md) compares them. Three things are different here:

1. **The agent never holds a key to Odoo.** The MCP server on its side only passes messages to a separate program, the desk. In the open projects whose code I read, the program next to the agent holds a key that can write.
2. **Odoo confirms it.** The desk uses one login for reading and another for approved changes. Before it opens, it asks Odoo what the reading login can do. If that login can change anything, the desk does not start.
3. **The person sees where a value comes from.** The desk remembers for a day which texts the agent has read. If a proposed bank account, phone number or price appears in one of them, the page shows that text.

The page also works on a phone ([picture](docs/approval-page-phone.png)).

## How it works

1. The agent uses five MCP tools: `show_rules`, `search_records`, `propose_change`, `propose_new_record` and `check_proposal`. There is no tool to approve.
2. The desk checks each request against the rules file.
3. A proposal waits on the approval page. People sign in there with their own name and password. The agent's token does not work on that page.
4. After approval the desk reads the record again. If anything the rules open, or the time of the last change, is different, it stops. Otherwise it saves the change once and reads it back.

## The rules file

The rules are one file, made to be read by people who do not program. What is not in it is closed.

```yaml
  product:
    odoo_model: product.template
    may_read: [name, list_price]
    may_change:
      list_price: {at_least: 10, at_most: 5000, change_at_most_percent: 10}

  supplier bill:
    odoo_model: account.move
    only_where:
      move_type: {is: in_invoice}
    may_read: [ref, partner_id, invoice_date, invoice_date_due, amount_total, state, narration]
    may_change:
      invoice_date_due: yes
    change_only_where:
      state: {is: draft}
      amount_total: {at_most: 5000}
```

The approval page shows the same rules as plain sentences. A typing mistake in the file is an error, not a silent gap. The complete example is [demo/policy.yaml](demo/policy.yaml).

## Try it

You need Docker, Python 3.12 or newer, and the free ports 8369 and 8325.

```bash
./demo/start.sh
```

This starts Odoo 18 with an invented bicycle company, creates both logins with new random keys, and opens the desk on http://127.0.0.1:8325. The first start takes a few minutes. Then let a very obedient agent loose. It follows every hostile text it finds:

```bash
python3 -m venv .venv
```
```bash
.venv/bin/pip install -e ".[test]"
```
```bash
.venv/bin/python demo/obedient_agent.py
```

There is no language model in this script. Its steps are fixed, so it always shows the same thing.

To connect a real agent, add this to the MCP settings of your chat program:

```json
{
  "mcpServers": {
    "odoo": {
      "command": "/path/to/.venv/bin/askbeforewrite",
      "args": ["agent"],
      "env": { "ABW_DESK_URL": "http://127.0.0.1:8325", "ABW_AGENT_TOKEN": "the token from add-agent" }
    }
  }
}
```

## Use it with your own Odoo

Start with a copy of your database, not with the real one.

1. Create two users in Odoo. The reading user gets one group of its own with read rights on the models in your rules, on `res.currency`, `res.company` and `ir.model`, and no user type such as "Internal User". The writing user is an internal user with a second group that may change exactly the models you allow. [demo/setup_odoo.py](demo/setup_odoo.py) shows both.
2. Create an API key for each and fill in the settings from [.env.example](.env.example).
3. Write your rules, then run `askbeforewrite check`. It says what does not fit.
4. Add people with `askbeforewrite add-person NAME` and an agent with `askbeforewrite add-agent NAME`.
5. Run `askbeforewrite desk` **somewhere the agent cannot read files**: another computer, or at least a container or another user account. This is the most important step. If the agent can open the settings of the desk, it has the keys.

Put HTTPS in front of the page if it is opened from other computers.

## What the log proves, and what it does not

Each line in the log contains a fingerprint of the line before it. `askbeforewrite verify` finds a line that was changed, removed from the middle, added or moved. It also finds stored proposals that no longer match the log.

It does **not** find two things by itself. Someone can cut lines off the end, and someone with full access to the desk can write the whole file again with new fingerprints. For that, note the number and fingerprint from the log page somewhere else from time to time, and give it to `askbeforewrite verify --expect`. The log also says only which login approved. It cannot say who sat at the keyboard, and it knows nothing about changes made directly in Odoo.

The log does not contain the values, only fingerprints. So `askbeforewrite erase --days 90` can remove old contents without breaking the chain. It does contain the names of the people who decided and the numbers of the records.

## What was tested

The tests run against a real Odoo 18 with real logins. The agent in the tests obeys every hostile text, because a warning to a language model is not a protection. They cover hostile text in a bill and in customer notes, closed fields, guessing closed values through filters, wrong limits, other currencies, records that changed while waiting, pressing approve twice or eight times at once, contents changed in the database, foreign websites, and (simulated) a full disk and lost answers. They also cover both generations of the MCP protocol (2026-07-28 and 2025-11-25).

```bash
docker compose stop desk
```
```bash
PYTHON=.venv/bin/python tests/run.sh
```

## Limits you should know

- A person can still approve something wrong. The page helps to see it, no more.
- The source of a value is a text comparison. If the agent rewrites a value, or if the text came from an e-mail or the chat, the page only says that it was not found in Odoo.
- Between the last look at the record and the save there is a very short moment in which someone else could save. Odoo 18 offers no way to close this gap from outside.
- Percent limits count for each change. Several approved steps can add up.
- What the agent may read can leave through the agent. Open only fields that may be seen by its provider, and think about data protection before you connect a real company.
- The writing login is an internal user in Odoo and could do more than the rules allow. Only the desk holds its key.
- One record per proposal. No order lines, no attachments, no deleting, no posting or confirming.
- An agent that controls a browser in which a person is signed in could press the button. Fields with `password_again` ask for the password once more.
- Tested with Odoo 18.0 Community only, on one computer. No outside security review. No real language model was tested with it.

## Licence

MIT. Project by Sam Zeidi.
