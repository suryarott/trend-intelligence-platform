# WhatsApp: the weekly buy brief template

WhatsApp only lets a business start a conversation with a template Meta has approved. The weekly brief is sent as this template
through the WhatsApp Cloud API (`apps/api/app/whatsapp.py`); its five parameters come from `apps/api/app/digest_text.py::whatsapp_params`.
Changing the wording here means submitting it to Meta again; changing the number or order of parameters also means changing the code.

## Submit in WhatsApp Manager (Message templates, Create template)

| Field | Value |
|---|---|
| Category | Utility (the client asked for this report; it is not marketing) |
| Name | `weekly_buy_brief` (setting `WHATSAPP_TEMPLATE_NAME`) |
| Language | English (`en`, setting `WHATSAPP_TEMPLATE_LANGUAGE`) |
| Header | none |
| Footer | `Trend Intelligence` |
| Buttons | none (the link is in the body, so one template serves every deployment's address) |

Body:

```
Your weekly buy brief is ready.

Orders to place this week: {{1}}
Estimated cost: {{2}}
Most urgent: {{3}}
New opportunities: {{4}}

Open your Buy List: {{5}}
```

Sample values Meta asks for when you submit:

| | Sample |
|---|---|
| {{1}} | `3` |
| {{2}} | `₹48,200.00 (1 has no unit cost yet)` |
| {{3}} | `Yoga mat (order 1,200 now), Cork block (order 40 by 2026-11-27)` |
| {{4}} | `2` |
| {{5}} | `https://app.trendintel.org/buy-list` |

## Settings on the API and the worker

- `WHATSAPP_ACCESS_TOKEN`: a permanent System User token with `whatsapp_business_messaging` (Business settings, System users).
  A temporary token from the API setup page expires in 24 hours.
- `WHATSAPP_PHONE_NUMBER_ID`: the sending number's Phone Number ID (WhatsApp Manager, Phone numbers), not the phone number itself.
- `INTEGRATION_ENCRYPTION_KEY` must already be set: numbers and Slack webhooks are stored encrypted.

Until both WhatsApp settings are set, each WhatsApp destination is recorded as failed ("not configured") in the report history;
nothing is faked as sent. Slack needs no setting of ours: each client pastes a webhook from their own workspace.

## Rules the code already follows

- A parameter can't be empty or contain a newline, a tab or more than four spaces in a row. Each parameter has wording for
  "nothing this week", and text is flattened to one line and cut at 300 characters.
- Meta bills each template message it delivers. The brief goes out only on the weekly schedule and on "Send test", never from
  "Make one now", and an organization can add at most 5 numbers.
