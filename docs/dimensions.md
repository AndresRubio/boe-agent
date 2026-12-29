# Dimensions

Dimensions describe who gives money, who receives it and what it is for. The three main ones (`entities`, `grantors`, `buyers`) are calculated from the current rows of the ledgers. The eight taxonomies come from BDNS, the national grants register.

| Table | One row per | Key | Source |
|---|---|---|---|
| `entities` | Recipient of grants | Tax number (NIF), or the BDNS person id when there is none | `grants` |
| `grantors` | Body that awards grants | Its three organisation levels, normalised | `grants` |
| `buyers` | Contracting authority | Tax number as published | `contracts` |
| `purposes` and seven more | Code of a BDNS taxonomy | The code | BDNS |

`entity_names`, `grantor_spellings` and `buyer_spellings` keep every spelling seen and how often.

The paying bodies of the two ledgers cannot be joined. BDNS gives levels and names, the gazette gives a tax number, and no identifier is shared. Recipients can be joined, by tax number.

## How the derived ones are recomputed

```bash
uv run python -m boe_agent.commands.entities
uv run python -m boe_agent.commands.grantors
uv run python -m boe_agent.commands.buyers
```

Each command reads all current rows and upserts the whole dimension in one transaction. It uses no network. The three follow the same rules:

- A key that disappears keeps its row with its counts at zero.
- An empty result is refused, and so is one that keeps less than 80% of the previous counts. There is no flag to skip this.
- Ties are broken in Python by code point order, so the same ledger always gives the same dimension.
- An advisory lock prevents two recomputes of the same dimension at once.
- Every percentage is printed with its numerator, denominator and population.

They are not versioned, because the ledgers already hold the history.

## Entities

An entity is a tax number. Records without one use `idPersona`, the person id of BDNS. On 20 November 2025, 144 such records came from 31 recipients. If a recipient later gets a tax number, the same row is promoted.

Names never join anything. The most frequent spelling becomes `preferred_name`, which is only for display. The tax number's check digit is not validated: the published value is kept.

`legal_form` is the first letter of the number when it is one of the 17 letters Spain assigns to organisations (Orden EHA/451/2008), and null otherwise. A null here with a tax number present usually marks a natural person, and the command prints how many there are ([scope and privacy](scope-and-privacy.md)). `is_ute` marks a UTE, a temporary joint venture, whose letter is `U`.

The table holds recipients of grants only. A company that has only won contracts has no row here. It is found through `contracts`, and [search](coverage-and-metrics.md) covers both.

### Entity kind

`entity_kind` groups recipients in five values. It is read from data files in `src/boe_agent/data/`:

| First letter | Kind |
|---|---|
| A, B, C, D, E, F, J, U | `company` |
| G, R | `nonprofit` |
| P, S | `administration` |
| H | `other` |
| V | `unclassified`, stated explicitly |
| N, W | No entry, so `unclassified` |
| Q | Decided one by one |

`Q` covers public bodies, universities, professional associations and religious or sports entities, so the letter alone says nothing. A list of 271 numbers, `entity_kind_exceptions.csv`, assigns each one its kind. Seven whose published name does not reveal what they are stay in `entity_kind_left_out.csv` with the reason. Any other `Q` is `unclassified`.

`V` is a mixture. In a 12-day sample it had 420 numbers, of which only 16 repeated, and 71.1% of its money went to economic interest groupings, mostly film companies. A list would not cover the next month.

On 2026-12-27, 1.575% of the grant money went to recipients without a kind. After editing a file, running `entities` applies the change.

## Grantors

BDNS identifies a grantor by `level1`, `level2` and `level3`, such as a region, a department and a directorate. The key is that triple with spaces collapsed and case folded, and nothing more. Accents and abbreviations are kept, so two different bodies are never merged.

`invente_code` is the state's inventory number for the body. It cannot be the key: 67.8% of the records in a 12-day sample from 2025 lack it. If one grantor appears with two codes, its row is written without a code and the command lists it.

Regions, provinces and town councils all appear as text levels. There is no official hierarchy behind them.

## Buyers

A buyer is the tax number published in the notice. Names, NUTS regions and departments seen with it go to `buyer_spellings`. Contracts without a buyer number are counted and reported.

A buyer can appear under several department codes. If they lead to the same policy domain, the domain is kept and the department is left empty. If they lead to different ones, the domain is 0 as well. The command lists both cases, and does not choose.

On 2026-12-27 there were 471 buyers with 600 spellings, and 2,135 grantors with 2,136.

### Policy domain

Contracts carry no purpose. `policy_domain` gives buyers an approximate one, using the purpose codes of BDNS, so that both ledgers can be read by subject. The file `policy_domain.csv` maps seven departments:

| Department | Code | Purpose |
|---|---|---|
| Health | 4335 | 9 |
| Culture | 4110 | 11 |
| Defence | 6110 | 2 |
| Interior | 7320 | 3 |
| Ecological Transition | 9575 | 16 |
| Transport | 9586 | 16 |
| Education and Sport | 9590 | 10 |

Zero means not mapped. The Finance ministry is not mapped, since it buys for others. Code 9207, "Otros Poderes Adjudicadores" (other contracting authorities), is a catch-all and says nothing about the subject. Ecological Transition is the most debatable row: it was mapped to infrastructure because of the water authorities under it, and the ministry also covers energy.

This is a statement about who buys. A ministry of health buying computers counts as health.

## Taxonomies

| Table | Codes | Table | Codes |
|---|---:|---|---:|
| `purposes` | 21 | `beneficiary_types` | 5 |
| `instruments` | 6 | `objectives` | 186 |
| `activities` | 22 | `regulations` | 9 |
| `regions` | 153 | `sectors` | 24 |

`python -m boe_agent.commands.taxonomies` downloads them. Unlike the dimensions above they are versioned, because they come from a source that can change them. Descriptions are stored as published.

A batch must keep at least 80% of the current codes, and an empty one is refused. `regions` is a tree with up to three levels: every region must have a current parent and the right depth, or the load is rolled back.

Only `instruments` is used when parsing grants. If that table is empty, the projection stops at once, since every record would go to quarantine. Grants do not state their purpose, so `purposes` serves the policy domain and cannot group grants.

## Decisions

Names are never matched. Joining similar spellings was rejected because a wrong match assigns public money to the wrong organisation, and a reader could not see it.

Mappings live on the dimension. Storing `policy_domain` or `entity_kind` on each ledger row was rejected, because one edit to a file would create a new version of every affected grant or contract.

There is no map from CPV to purpose. Deriving the subject from what was bought was rejected. CPV is the EU's list of goods and services, and it describes the object of the contract and not the policy behind it.

Unknown values stay visible. Guessing a kind for `V`, or a domain for an unmapped department, was rejected in favour of an explicit value that the coverage figures count.
