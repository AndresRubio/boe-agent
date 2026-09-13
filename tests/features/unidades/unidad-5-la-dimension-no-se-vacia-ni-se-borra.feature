Feature: An empty batch never empties the dimensión, and nothing is ever deleted
  The criterion said from the side where the value lives: what must **not**
  happen. Global Constraint 5 of the unit and invariant 4 of the project
  ("a suspiciously empty result is an error state, not data"), one level
  below where units 2 and 4 met it.

  The damage is measured, not hypothetical. Applying an empty projection
  would set `veces = 0` on every grafía, leave every entidad ranking at
  zero, and return a perfectly normal-looking reparto -- which is the exact
  shape of the unit 4 incident, where 289 of a day's 291 live records were
  buried while the reconciliation returned True. `DimensionVacia` catches
  the extreme; `DimensionMenguada` catches the same failure seen halfway,
  where most of the **recuentos** the dimensión held stop arriving.

  Recuentos and not distinct strings, and the distinction is not academic:
  the fix round's first Critical was a guard that counted grafías, so
  burying 1,792 of the 1,925 rows of `Q2866001G` while leaving one row per
  grafía destroyed 93.1% of `veces` in silence. This scenario's assertion
  is written so that guard would fail it -- it requires the refusal to name
  what the dimensión actually held, recounted from `entidad_nombre`, and
  counting grafías would name 133 where it held 1,925.

  Which is also why the assertion does **not** check the wording of the
  message. A scenario that pinned the word "supervivientes" would have gone
  red on that very fix, and for nothing: the vocabulary of an exception is a
  property of the sentence someone wrote, exactly as a count of grafías is a
  property of a moving window. What the refusal owes its reader is the two
  figures it compared and the threshold, so a loss of three can be told from
  a loss of a hundred and thirty.

  **The counterweights are load-bearing, and they are the class that has
  found the most defects in this unit.** A guard that refuses *every* empty
  projection would also satisfy the first scenario while leaving the very
  first run of all with no way home; a guard that refuses *every* loss
  protects exactly as much as one that does not exist. Both are here, and
  both read the tables.

  "Nothing is written" is read at the grain of the damage: the whole
  contents of `entidad` and `entidad_nombre`, `veces` included, compared
  row by row before and after. Counting rows cannot tell "the dimensión is
  intact" from "every grafía was zeroed", and the zeroing is the damage
  itself.

  @db
  Scenario: Burying every current concesion does not empty the dimensión
    Given a projected dimensión, and then every concesion buried in L1
    When the entidad dimension is projected again
    Then it refuses as an empty dimensión over a base that holds recuentos
    And entidad and entidad_nombre are byte for byte what they were, veces included

  @db
  Scenario: A projection that would lose most of the recuentos is refused
    Given a projected dimensión, and then all but a handful of its concesiones buried
    When the entidad dimension is projected again
    Then it refuses as a menguada dimensión, naming what the dimensión held and what would survive
    And the two figures it names are recuentos and not distinct grafías
    And entidad and entidad_nombre are byte for byte what they were, veces included

  # Los dos contrapesos. Sin ellos, una guarda que rechace todo pasa los
  # dos escenarios de arriba y deja la proyección inservible.
  @db
  Scenario: A freshly migrated base projects to zero without refusing anything
    Given a base with the migraciones applied and nothing in L1
    When the entidad dimension is projected
    Then nothing is refused, and entidad and entidad_nombre are empty

  @db
  Scenario: A small loss is applied, and the grafía that stopped appearing keeps its fila with veces zero
    Given a projected dimensión, and then one of its concesiones buried in L1
    When the entidad dimension is projected again
    Then nothing is refused
    And the grafía that stopped appearing is still there, with veces zero
    And every other grafía keeps the veces of the concesiones that still carry it

  # "Nada se borra nunca" como propiedad de las sentencias, y no sólo de lo
  # que queda en la tabla: una proyección que borrase y reinsertase dejaría
  # el mismo contenido y habría perdido toda grafía que no vuelva a llegar.
  @db
  Scenario: The projection issues no DELETE and no TRUNCATE, ever
    Given a projected dimensión, and then one of its concesiones buried in L1
    When the entidad dimension is projected again with every statement spied on
    Then no DELETE and no TRUNCATE reached the base, and the upserts did
