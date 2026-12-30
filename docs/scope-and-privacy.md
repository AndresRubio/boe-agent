# Scope and privacy

The project audits public money that goes to organisations. It mirrors each source's own decision about disclosure: it does not keep a person the source hid, and it does not hide what the source published under a legal duty.

Any figure about grants should therefore say "grants to organisations". Most BDNS records go to individuals and are outside it.

## The two rules

| Source | Rule |
|---|---|
| BDNS (grants register) | A record whose recipient is masked belongs to a natural person. It is dropped before anything is stored |
| BOE (official gazette) | Every awardee of a published contract is kept, with its name as published |

### Grants

BDNS hides the tax number of a natural person with asterisks, so the recipient field starts with `*`. The first filter, in `src/boe_agent/sources/bdns.py`, tests that character. A missing or unreadable recipient is treated as a person too: the filter fails closed.

Each page keeps the number of records dropped. That count makes the filter auditable without keeping anything about the people.

The size of what is dropped varies little on large days:

| Day | Received | Kept | Dropped |
|---|---:|---:|---:|
| 2025-11-03 | 2,199,126 | 4,596 | 2,194,530 |
| 2025-12-01 | 2,147,632 | 4,291 | 2,143,341 |

Most of it is one kind of aid. Purpose 15, transport subsidies, holds 63.0% of all the 2025 records. It includes the travel discount for residents of the islands, Ceuta and Melilla, and every record sampled from it went to an individual.

A name that merely looks personal is not used to drop anything. In 2,622 records checked, no masked recipient had a name that looked like an organisation.

### Contracts

About 4% of the awardees in the gazette carry a masked tax number, and those include companies: Supeim, S.L. was published as `****6112*`. The mask tells nothing about who the awardee is. The name stays, the masked text stays, and the row has no usable tax key. Coverage figures report how many contracts and how much money are in that position.

A masked number is never used as an identifier. Two awardees with the same mask can be different parties, so the contract's key uses the published name.

## Four layers

Dropping people at the edge is one test in one place. Three more layers catch a mistake there:

1. In the page store, writing a page that still holds a masked recipient raises an error. The message gives the day, page and position, and never the value.
2. In the parser, a masked recipient found when building a grant stops the run. It does not go to quarantine, because it means our own filter failed.
3. In the database, `CHECK` constraints on `grants` refuse an asterisk in the recipient's columns.
4. In quarantine, the description of a problem is cleaned of mask characters before it is written.

An asterisk elsewhere in a BDNS record is an ordinary data problem and does go to quarantine.

## Two known exceptions

Natural persons can still be present in two cases. Both are bounded.

The first is foreign natural persons in BDNS. The register masks Spanish identifiers. It publishes some foreigners without a mask, and they pass the filter. Over 12 days they were 29 of 29,413 records kept, or 0.099% (2026-09-13). They stay as published. The recompute of [entities](dimensions.md) counts tax numbers that do not belong to a legal person, so growth would be visible.

The second is sole traders in the BOE. A self-employed person who wins a contract is named in the gazette because procurement law requires it. The number cannot be measured, since the notice does not say whether an awardee is a sole trader. The law that orders the publication is what bounds this case.

Test fixtures contain neither. Where a test needs a natural person, the name and number are made up.

## What the project never does

- It does not undo a mask or guess the number behind it.
- It does not match names to join records. The Red Cross, Q2866001G, appears with 133 spellings in 5,867 records; its tax number joins them.
- It does not split a UTE (a temporary joint venture) into its members.
- It does not enrich a natural person with data from elsewhere.
- It does not serve, index or send to a language model the raw stores described in [storage](storage.md).

The event log has its own privacy rules in [logging](logging.md), and the masking that applies to the question box is in [chat](chat.md).

## Decisions

People are dropped before anything is stored. Keeping everything and filtering in queries was rejected: a store of millions of individuals would be a risk with no use for this audit. The price is that a record dropped by mistake has to be downloaded again.

The source's mask is the test. A name classifier was rejected because it would be wrong in both directions, and the source has already made the decision with better information.

The gazette is not masked. Hiding awardees of public contracts was rejected because the law requires their publication. It would also hide companies, given that the masked numbers include them.

Unmasked foreigners are kept. Dropping them by the shape of the number was rejected: the source chose to publish them, and the share is measured and small.
