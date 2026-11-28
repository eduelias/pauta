# Campaign automation: rules that open pedidos, client notices, client history

* **Author:** eduelias
* **Date:** 2026-11-28
* **Status:** concepts brief; open choices decided 2026-11-28
* **Scope check:** Ponytail, level full. Postgres (stage 1) and sellers
  (`docs/designs/2026-11-22_tenants-and-sellers.md` on `docs/seller-access`) are kept in
  mind and not worked on.

## Overview

On 2026-11-27 the team's campaign manager asked for three things in the partners' group,
so that the salesperson spends less time on operations:

1. **Rules that open a pedido by themselves.** Example given: "when leads do not keep pace
   with the last 2 days, open a pedido to change the creatives". The salesperson is to
   write the rules as "when X → do Y".
2. **Automatic notices to the client:** an e-mail when the ad balance is running out,
   another when it ran out, and a weekly report with the campaign's numbers. E-mail was
   suggested as the easier channel; WhatsApp would be preferred.
3. **A client history:** every finished pedido and the campaigns' results on the client's
   page, clear enough to open in a renewal meeting.

Target users: the campaign manager and the salesperson today; agencies and sellers later.

## Analysis

What Pauta 1.18.0 already has, read from the code on 2026-11-28:

| Ask | Already there | Missing |
|---|---|---|
| 1. Rules | `overview.flags` computes, per client, over the last 7 full days against the 7 before: results down N% at the same spend, results to zero with more spend, cost per result up N%, balance under N days or gone, no delivery since yesterday, no fresh Meta data, not reviewed for N days. Thresholds are the team's own in Configurações → Campanhas (`CAMPAIGN_DEFAULTS`). The pedido kinds "Novos criativos", "Ajustar verba" and others exist. `Store.create_request` already sends the push notification. | Opening a pedido when a flag appears. The flags are computed only inside the `GET /api/campaigns/overview` handler, so nothing runs them without someone opening the screen. |
| 2. Notices | Balance flags; "Avisar do saldo" and "Enviar resumo" open WhatsApp with the text written (one tap, a person sends). Public report link (`report.py`, 5 days). | Any sending: there is no e-mail code, no e-mail field on the client, no record of what was sent, no unsubscribe. `pauta.cc` publishes DMARC `reject` and has receive-only forwarding, so nothing can send as `@pauta.cc` today. |
| 3. History | Client page: open pedidos, "Histórico" of finished pedidos as cards, a Meta card with the last 30 days per campaign and balances. Every pedido change is an `event` row. `/api/campaigns?client=&since=&until=` sums any period. | A period to choose, the client's totals for it against the period before, and the finished pedidos as a dated list in that period. No new data is needed. |

Weak points and counter-arguments:

- **The 2-day window in the example is too short.** `overview.py` compares 7 full days
  because conversions keep arriving for days after a click and today's numbers are still
  moving. A 2-day comparison on a client spending a few reais a day fires on noise, and a
  rule that opens pedidos on noise trains the team to close them unread. Counter-argument:
  the salesperson knows these accounts; if he still wants a short window, make the window
  length one more setting instead of a second rule engine.
- **Automatic pedidos can flood the board.** A flag stays on for up to 7 days after the
  fix, because both windows are 7 days. Without a guard the hourly sync would reopen the
  pedido every hour after it is closed.
- **Automatic e-mail to clients is a step change in risk.** A wrong number or a wrong
  client in an e-mail goes to a customer with no human in between, under the agency's
  name. Today a person reads every message before it leaves. It also needs a sending
  provider, DNS changes, a legal basis under LGPD and an unsubscribe path.
- **Sellers change who may talk to a client.** The seller programme's owner said the team
  has no contact with a seller's clients. A notice sent by Pauta to such a client must go
  out in the seller's (or tenant's) name, or not at all.
- **WhatsApp sending without a person** needs Meta-approved message templates, the
  client's opt-in, a cost per conversation and another Meta review, while the Publicações
  App Review is still "Review in progress" (checked 2026-11-28, submitted 2026-11-22).

Ideal final result: the team learns about a problem from a pedido that opened itself, the
client learns about the balance before the leads stop, and nobody writes the same
sentence twice; with no new subsystem to maintain.

## Goals vs. Non-Goals

* **In-Scope Goals:**
  * After each sync pass, a flag the team chose opens one pedido of the kind the team
    chose for it, assigned to nobody, with the flag's sentence as "o que fazer". The same
    client gets no second automatic pedido of that kind while one is open or for 7 days
    after one was created.
  * In Configurações → Campanhas, a list "Abrir pedido quando" maps each flag to a pedido
    kind or to nothing. Default: nothing, so an upgrade changes no one's board.
  * The flags' computation moves out of the route into one function that both the route
    and the sync call, so the screen and the rules can never disagree.
  * Client page: a period chooser, the client's totals for the period with the change
    against the period before, and the finished pedidos in that period by date.
  * The two balance notices are covered without e-mail first: the balance flag can open a
    pedido "Avisar cliente do saldo", and that pedido carries the existing one-tap
    WhatsApp text.
* **Out-of-Scope Non-Goals:**
  * A configurable workflow or rule builder (the owner already said no in the group).
  * New flag types before the salesperson's list arrives; each is about 10 lines once it
    does (frequency and CTR are already computed for the report card).
  * Sending WhatsApp messages without a person.
  * Per-client choice of e-mail period and content.
  * Anything for sellers or tenants; Postgres.

## Alternatives Weighed

* **A rule engine where the team writes "when X → do Y" in the app.** Rejected by author:
  it raises the system's complexity in every direction (stated in the group on
  2026-11-28); fixed hooks over existing flags cover the example given.
* **A new table for automatic-pedido state.** Rejected under Ponytail: the open pedido
  itself, its kind, its client and its creation date are enough to decide "already
  opened", so no schema change and nothing extra to move to Postgres.
* **Running the rules when someone opens Visão geral.** Rejected: the point is that nobody
  has to open it.
* **A separate history page or report.** Rejected under Ponytail: the client page already
  holds the history and the Meta card; it needs a period and totals, not a new screen.
* **Building the e-mail code now behind a switch, provider later.** Rejected under
  Ponytail: code for a provider nobody chose is code written twice.

## Key Decisions & Staging for Next Steps

Decided (mechanical, one defensible answer):

* No new table for points 1 and 3. Point 1 stores its mapping in the existing `setting`
  row `campaigns`, next to the thresholds. Both survive the move to Postgres unchanged
  and fall under the sellers' row policies, which filter by client.
* Automatic pedidos have `created_by` NULL, and their `created` event shows "Pauta" as the
  author.
* Order of work: 3 (client history), then 1 (rules), then the WhatsApp path of 2. Each is
  its own pull request with tests first (`tdd`), `make check` before pushing.

Decided by the author on 2026-11-28 (in place of an EGM draft gate):

1. **Repeats:** no second automatic pedido of a kind for a client while one is open, or
   within 7 days of the last one being created.
2. **Look on the board:** like any pedido: "A fazer", "Média", author "Pauta", the flag's
   sentence as "o que fazer", the usual push notification.
3. **E-mail:** later. No provider chosen yet (asked 2026-11-28: "leave this off for now");
   when it comes back, the shape is a sending subdomain (for example `avisos.pauta.cc`) with
   its own DKIM, SPF and DMARC, so the apex's DMARC reject stays, and stdlib SMTP.
4. **Weekly report:** waits for e-mail; no weekly pedido in the meantime.

Still waiting on: the salesperson's list of rules ("when X → do Y").
