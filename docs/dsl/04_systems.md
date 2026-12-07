# Gridponder DSL — System Catalog

## `pulse_network` (DSL 0.12)

A reusable cascade system for synchronous orthogonal pulse puzzles. It replaces
per-cell rule expansion with one bounded wave algorithm. It consumes a
`cell_transformed` event on `controlsLayer` whose `toKind` is `pressedKind`,
only while that cell still holds `pressedKind`, and restores `readyKind`.
Use a normal `terrain_edit` action to press controls. Levels can enable the
network through `systemOverrides`; disabled networks do nothing.

Configuration is pack vocabulary, not fixed engine entity names:

| Fields | Meaning |
|---|---|
| `controlsLayer`, `pressedKind`, `readyKind` | Accepted trigger and its reset state. |
| `lightsLayer`, `offKind`, `onKind` | The two stable light states. Only cells holding these kinds receive pulses. |
| `risingKind`, `fallingKind` | Transient notification kinds emitted before settling a flipped light. |
| `objectsLayer`, `relayKind` | A relay forwards only when a non-cancelled pulse changes it from OFF to ON. |
| `signalsLayer`, `idleKind`, `hitKind`, `cancelledKind`, `burstKind` | Per-tap visual processing states, reset at the next accepted press. |
| `flipKinds` | Controls that flip themselves and their four orthogonal neighbours. |
| `fuseKinds` | Optional map from a one-use flip control to its spent kind. Its control-layer cell is removed after use. |
| `writeKinds` | Optional control-kind map to `onKind` or `offKind`. Writes affect neighbours and protect them from further processing this tap. |
| `delayKinds` | Optional map from an empty store to its loaded kind. Loaded stores release after the next press's direct changes. Pressing a loaded store releases without reloading. |
| `queuedVariable` | Optional 0/1 variable indicating whether this press loaded a new store. |
| `collisions` | Default `true`: same-wave opposites cancel; a perpendicular pair bursts. Cancellation takes precedence. `false` disables both effects. |
| `bursts` | Default `true`. Set `false` to merge perpendicular arrivals into one flip without forwarding from ordinary cells. Opposite cancellation still follows `collisions`. |
| `activateMovedRelays` | Default `false`. With movement events enabled, a light permutation that changes a relay from OFF to ON seeds the same first wave as a direct activation. Changed destinations are protected from further pulses that press. ON-to-OFF and unchanged states do not seed. |

A ready control outside `flipKinds`, `writeKinds`, and `delayKinds` simply
advances time, allowing stores to release. Every pulse travels exactly one
orthogonal edge. A relay turning ON or a perpendicular burst sends the next
wave; ordinary single-hit lights do not forward. Each light processes at most
once per press, including cancellation. Later arrivals are ignored.

Directions are bit sets combined with OR, never arithmetic counts. Current
and next waves use separate buffers, so arrivals from different waves cannot
collide. Only the board, control availability, stores and optional queue flag
persist; wave buffers are local to one execution.

Events include the usual `cell_transformed`, fuse-removal and optional queue
`variable_changed` notifications.

The built-in engine systems, their execution order, and the per-system configuration reference.

## 1. System Architecture

### Execution Phases

Each system declares which phase(s) it participates in. During a turn, phases execute in this fixed order:

| # | Phase | Purpose |
|---|-------|---------|
| 1 | `input_validation` | Engine validates action legality. No system runs here — this is engine-internal. |
| 2 | `action_resolution` | Primary action executes (avatar moves, tiles slide, overlay shifts, etc.). |
| 3 | `movement_resolution` | Secondary movement triggered by the primary action (pushing, teleporting). |
| 4 | `interaction_resolution` | Reserved for future systems. In v0.5, item/environment interactions are handled by rules in phase 5. |
| 5 | `cascade_resolution` | Chain effects: rules evaluate, emitters fire, gravity settles. Repeats up to `maxCascadeDepth`. |
| 6 | `npc_resolution` | Autonomous NPC behavior executes. |
| 7 | `goal_evaluation` | Win and lose conditions are checked. |

**Derived state.** Between phases 6 and 7 — after every system's NPC resolution
and the rules pass over NPC events, so once the board has finished changing —
each enabled system may write *derived variables*: values that are pure
functions of the settled state, such as a pan's weight or a machine train's
status, published for `ui.readouts`. The same pass runs once at level load,
after every system's load settle. A system only reads the board here and emits
no events; because a derived variable is determined by the rest of the state,
it adds no distinctions to the state key (solver dedup, undo and preview are
unaffected). Every such variable is opt-in through the owning system's config,
so a pack that does not ask for one sees exactly the state it saw before.

### Events

Systems emit **events** as they modify state. Events accumulate during phases 2–4 and are consumed by rules during phase 5. See [05_rules.md](05_rules.md) for the full event catalog.

### Interaction Protocol

Systems interact through:
1. **Shared state** — all systems read/write the board, avatar, and variables. Phase ordering determines visibility.
2. **Events** — systems emit events; rules (and some systems) react to them.
3. **Phase ordering** — a phase-3 system always sees state changes from phase 2.

Systems never call each other directly.

### Observation Hooks

A system may publish text for agent observations; this never changes state.
Two optional hooks exist, with identical behavior in both engines:

- **Object detail lines** — printed indented under a multi-cell object in the
  "Multi-cell objects" block, in named and anonymous mode, so they must not
  contain pack vocabulary. Lines from all systems are printed in system
  declaration order; a line repeated by several systems prints once.
- **Status block** — a header line plus entries, printed after the
  multi-cell object block in named mode only. Each enabled system's block is
  printed separately, in system declaration order.

Built-in users: `sliding_blocks` (object detail `axis: <axis>` when the
object's `axis` param is a non-empty string) and `elastic_block` (target
status block).

### Config Override

Levels may override specific config fields per system via `systemOverrides`. Overrides are shallow-merged onto the game-level config.

---

## 2. System Catalog

### 2.1 `avatar_navigation`

**Purpose:** Move the avatar one step per `move` action. Enforce boundaries and solid collisions.

**Phase:** `action_resolution`

**Events emitted:** `avatar_entered`, `avatar_exited`, `move_blocked`

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `directions` | array of strings | `["up","down","left","right"]` | Allowed movement directions. |
| `solidHandling` | string | `"block"` | What happens when moving into a solid cell: `"block"` (reject move) or `"delegate"` (let later systems handle, e.g. push or consume). |
| `solidLayers` | array of strings | `["objects"]` | Layers checked for a `solid` blocker, in order; the first match wins. Packs that place blockers elsewhere — NPCs on `actors`, for instance — have to list that layer explicitly. |
| `yieldingLayers` | array of strings | `[]` | Layers where a blocking entity is let through instead of blocking, if it's a `follower_npcs` `patrol`/`clockwise` NPC genuinely about to vacate that cell this same turn (predicted from board state as it stands at the start of the turn — see `follower_npcs`' shared step-prediction helper). Never applies to a chasing behavior (`toward_avatar`/`toward_tag`/`toward_color`) or to a shafted (train) member, both of which still block exactly as before — predicting a chasing behavior here would be a circular dependency on the avatar's own move. Empty by default, so this changes nothing for a pack that never sets it. |
| `moveAction` | string | `"move"` | Which action id triggers navigation. |
| `validGroundTags` | array of strings | `[]` | When non-empty, the target's ground cell must carry one of these tags. Empty keeps the void-only check, so packs that omit the field are unaffected. |
| `groundLayer` | string | `"ground"` | Layer checked by `validGroundTags`. |
| `faceOnBlockedMove` | boolean | `false` | Turn `avatar.facing` to the attempted direction even when the step is refused. Off by default for a reason beyond compatibility: `facing` is part of state identity, so a blocked move stops being a no-op and becomes a fresh search node — solvers expand what used to collapse, and the benchmark harness's repeated-state detector no longer recognises an agent bouncing off a wall. Turn it on only where leaning on an obstacle is a real move. |

**Behavior:**
1. Compute target position from direction.
2. Check bounds — reject if out of grid.
3. Check ground layer — reject if `void`.
4. If `validGroundTags` is non-empty, reject unless the `groundLayer` cell at the target carries one of those tags. This is how a game makes some non-void terrain unwalkable — landed debris, deep water, a roof you may stand beside but not on.
5. Check the `solid` tag on each layer in `solidLayers`, in order:
   - If the blocking entity's layer is listed in `yieldingLayers` and it resolves to a `follower_npcs` `patrol`/`clockwise` NPC that is predicted to move off this cell this turn, treat the cell as if it were empty and fall through to step 6.
   - `"block"`: reject move.
   - `"delegate"`: mark the move as pending. Emit `move_blocked` with the target position and blocker kind. Later phases (push) or rules (`resolve_move` effect) may complete or reject the pending move.
6. If not blocked, move avatar to target. Emit `avatar_exited` for old position, `avatar_entered` for new position.
7. Update `avatar.facing` to the movement direction. With `faceOnBlockedMove`
   the turn also happens on a move that never lands, since a blocked move still
   spends the turn and turning is the only feedback that anything happened —
   at the cost described in the field's row above.

---

### 2.2 `push_objects`

**Purpose:** Allow the avatar to push configured objects into adjacent empty cells.

**Phase:** `movement_resolution`

**Events emitted:** `object_pushed`, `object_placed`, `avatar_entered`, `avatar_exited`

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `pushableTags` | array of strings | `["pushable"]` | Tags identifying pushable entities. |
| `validTargetTags` | array of strings | `["walkable"]` | Tags the destination ground must have. Also allows `null` (empty objects layer) cells. |
| `chainPush` | boolean | `false` | Whether pushing into another pushable triggers a chain push. |
| `blockingLayers` | array of strings | `[]` | Layers **besides `objects`** that stop a push, checked at both the push and chain destinations. Empty keeps the old behaviour, where only the objects and ground layers were consulted and a pushable travelled straight through an NPC on `actors`. Listing `objects` has no effect: the push logic owns that layer, including chain-push semantics a generic check would break. |
| `blockingTags` | array of strings | `["solid"]` | Tags that block a push on `blockingLayers`. Empty means any entity on those layers blocks. |
| `toolInteractions` | array | `[]` | List of item-based destruction interactions. Each entry: `{ "item": "<kind>", "targetTag": "<tag>", "consumeItem": false, "animation": "<name>" }`. When the avatar holds the specified item and moves into an entity with the specified tag, the entity is destroyed and the avatar enters the vacated cell. `consumeItem` (default `false`) controls whether the item is removed from inventory. `animation` (optional) names an animation defined on the target entity kind to play before removal. Applies before pushable logic — works on any solid entity, not just pushable ones. |

**Behavior:**
1. When avatar movement targets a cell with an entity in the objects layer:
   a. Check `toolInteractions` in order. If any interaction matches (avatar holds the required item, entity has the required tag), destroy entity, optionally consume item, play animation if configured, move avatar. Skip remaining push logic.
   b. If entity is not pushable, movement fails.
   c. Compute push destination (one cell further in movement direction).
   d. Check push destination: must be in bounds, ground must have a `validTargetTags` tag, no `blockingTags` match on any `blockingLayers` layer, and the objects layer must be empty (or have a matching tag if `chainPush`, in which case the chain destination is checked the same way).
   e. If valid: move pushed object, then move avatar into vacated cell.
   f. If invalid: movement fails, avatar stays.
2. Emit `object_pushed`, `object_placed` for pushed object; standard avatar events.

---

### 2.3 `sliding_blocks`

**Purpose:** Move rigid `multiCellObjects` directly, one cell at a time, using a `move` action that carries both a start `position` and a `direction`.

**Phase:** `action_resolution`

**Events emitted:** `multi_cell_object_moved`, `multi_cell_object_exited`,
`variable_changed` (only when an object exits)

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `moveAction` | string | `"move"` | Action id that triggers block movement. |
| `groundLayer` | string | `"ground"` | Layer checked for valid destination and exit cells. |
| `validGroundTags` | array of strings | `["walkable"]` | Tags required on the ground cell for every destination cell that remains on the board. |
| `blockingLayers` | array of strings | `["objects"]` | Ordinary board layers that can block a sliding object. |
| `blockingTags` | array of strings | `["solid"]` | Tags that block movement on `blockingLayers`. Empty means any entity on those layers blocks. |
| `coverableTags` | array of strings | `[]` | Blocking entity tags that ordinary sliding objects may overlap, for example a floor hatch or pressure plate that remains present under a block. |
| `coverableBlockedRoles` | array of strings | `[]` | Object roles that must still treat `coverableTags` as blocking. This lets scenery cover a tagged cell without allowing a protected role to enter it. |
| `escapeRoles` | array of strings | `[]` | Multi-cell object roles allowed to leave the board through an exit edge. |
| `exitTags` | array of strings | `["exit"]` | Ground tags that permit a configured escape role to leave the board. |
| `escapedVariable` | string | `"escapedCount"` | Variable incremented when a multi-cell object exits. |

**Multi-cell object params:**

| Field | Type | Description |
|-------|------|-------------|
| `axis` | string | `"horizontal"`, `"vertical"`, `"both"`, or any other value to make the object immovable. |
| `role` | string | Semantic role used by `escapeRoles`, `coverableBlockedRoles`, and other systems. |
| `movementGroup` | string | Optional nonempty group identifier. Selecting any member requests one simultaneous step for every remaining member with this identifier. Missing, empty, or non-string values leave a block independent. |
| `movementTransform` | string | Direction in the group's shared frame: `identity` (default), `invert`, `mirror_x`, or `mirror_y`. Missing or unknown values use `identity`. Only affects movement relative to other group members. |

**Presentation convention:** Give directly manipulated multi-cell entity kinds
the semantic tag `sliding_block`. UI clients may use this tag to render those
objects above ordinary cell layers and to show selection feedback. The engine
does not require the tag; movement is determined by the action and object
params above.

**Behavior:**
1. Read the action's `position` and find the `multiCellObject` occupying that cell.
2. Reject the action if no block is found or if the block's `axis` does not allow the requested `direction`.
3. Compute the block's translated cells one step in that direction.
4. Reject the action if any translated cell collides with another multi-cell object, a new blocking entity, void, out-of-bounds space, or invalid ground. Rejected actions leave the board, variables, counters, and undo history unchanged. A block may continue to overlap a blocking entity that was already under one of its old cells. It may enter a blocking entity tagged by `coverableTags` only when its role is not listed in `coverableBlockedRoles`.
5. If the translated cells leave the board, allow the move only when the block's `role` is listed in `escapeRoles` and its leading edge is currently on a ground cell tagged by `exitTags`. Remove the object, increment `escapedVariable`, and emit `multi_cell_object_exited`.
6. Otherwise, replace the block's cell list with the translated cell list and preserve each cell's optional sprite mapping.

**Movement groups:** Members with the same `movementGroup` share one accepted
action and one undo step. Transforms use the same vocabulary as
`coupled_actors.directionTransforms`. The selected member always moves in the
requested direction; its transform converts that direction to the shared frame,
then each member's transform determines its own direction. For example, members
with `identity` and `invert` move oppositely regardless of which is selected.
Two members with equal transforms move together. Existing ungrouped objects
retain their original behavior.

Every member must satisfy its own axis, terrain, role, and collision constraints.
All destinations are validated before anything moves. Members may follow into
cells vacated by another member, but overlapping destinations and head-on cell
exchanges are rejected. A rejected group action changes no state or counters.
Configured exits are checked per member; an exiting member is removed while
other members remain linked. A failed exit vetoes the entire action.

After committing the complete result, emit the existing movement or exit events
for each member in board object order. Each event reports that member's actual
direction. Existing event-driven systems therefore observe the complete final
board. Per-cell sprite mappings move with their cells. Text observations expose
a neutral numbered group label and the transform, without exposing the authored
group identifier. Clients can use these observations to explain relationships.

The system does not contain collection, visibility, inventory, or door logic.
Compose it with [`line_of_sight`](#213-line_of_sight) and ordinary rules when
those mechanics are needed.

**Gesture convention:** UI clients should map a drag start cell to `position` and the drag direction to `direction`. There is no separate engine-level selection state.

---

### 2.4 `portals`

**Purpose:** Teleport avatar (or objects) between paired portal entities.

**Phase:** `movement_resolution`

**Events emitted:** `avatar_entered`, `avatar_exited`

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `teleportTags` | array of strings | `["teleport"]` | Tags identifying portal entities. |
| `matchKey` | string | `"channel"` | Entity parameter used to match portal pairs. |
| `endMovement` | boolean | `true` | Whether teleport ends the move (avatar lands on exit portal). |
| `teleportObjects` | boolean | `false` | Whether pushed objects can also teleport through portals. |
| `actorLayer` | string | — | When set, actors on this layer are also teleported on `actor_entered` events. |
| `actorPositionVariable` | string | — | Runtime variable updated to the actor's new position after teleport. |
| `trailClearing` | array | `[]` | Per-actor-kind trail clearing on teleport. Each entry: `{ "actorKind": "<kind>", "trailLayer": "<layer>", "trailKind": "<kind>", "restoreKind": "<kind>", "budgetVariable": "<var>" }`. When an actor of `actorKind` teleports, all tiles of `trailKind` on `trailLayer` are replaced with `restoreKind` (or removed if omitted) and the count of cleared tiles is added to `budgetVariable`. Use this for snake-like games where body trail should disappear on portal entry and the snake's length budget is restored. |
| `clearTrailAtPortalCells` | boolean | `false` | When `true` and `trailClearing` is configured, each cascade pass erases any trail tile found on a portal cell (without restoring budget). This keeps portal cells permanently traversable — neither the entering snake's step-off trail nor a previous snake's trail can block them. Enables bidirectional, multi-snake reuse of the same portal pair. |

**Behavior:**
1. When avatar enters a cell with a `teleportTags` entity:
   a. Read `matchKey` parameter (e.g., `channel: "blue"`).
   b. Find the paired portal with the same value.
   c. Move avatar to paired portal position.
   d. If `endMovement`: turn continues from portal position. If `false`: avatar continues moving in original direction.
2. If `teleportObjects` and an object is pushed onto a portal: teleport object similarly.
3. If `actorLayer` is set, actors on that layer that receive an `actor_entered` event at a portal cell are teleported to the matching exit portal. After relocation, `trailClearing` is applied: for each matching entry, all tiles of `trailKind` on `trailLayer` are cleared to `restoreKind` and the cleared count is added to `budgetVariable`. This makes a snake's body vanish when it enters a portal and restores the full length budget to spend as it exits.
4. If `clearTrailAtPortalCells` is `true`, each cascade pass additionally scans all portal cells and removes any trail tile from the configured `trailClearing` layers. The normal move budget cost for stepping off the portal still applies; only the trail tile is suppressed. This ensures portals remain open for re-entry regardless of how many actors have passed through them.

---

### 2.5 `slide_merge`

**Purpose:** Slide all mergeable tiles in the swipe direction; merge matching tiles.

**Phase:** `action_resolution`

**Events emitted:** `tiles_slid`, `tiles_merged`, `cell_cleared`

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `mergeableTags` | array of strings | `["mergeable"]` | Tags identifying slideable/mergeable entities. |
| `mergeAction` | string | `"move"` | Which action id triggers sliding. |
| `mergePredicate` | string | `"equal_value"` | When two tiles merge: `"equal_value"` (same `value` param). |
| `mergeResult` | string | `"sum"` | Result of merge: `"sum"` or `"double"`. |
| `mergeLimit` | integer | `1` | Max merges per tile per action. |
| `blockerTags` | array of strings | `["solid"]` | Tags that stop sliding. |
| `wrapAround` | boolean | `false` | Whether tiles wrap around the board. |

**Behavior:**
1. On action, determine slide direction from action params.
2. Process rows/columns in slide direction order.
3. Each mergeable tile slides until hitting a boundary, blocker, void, or another tile.
4. If tile meets another tile with matching `mergePredicate`: merge. New tile has `mergeResult` value.
5. Each tile can merge at most `mergeLimit` times per action.
6. Emit events for each slide and merge.

---

### 2.6 `queued_emitters`

**Purpose:** Release one item per turn from each multi-cell emitter whose exit cell is empty.

**Phase:** `npc_resolution` (runs once per turn, after all slides and cascades have settled)

**Events emitted:** `item_released`

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `emitterKind` | string | `"pipe"` | Multi-cell object kind that acts as an emitter. |

**Behavior — unidirectional pipe** (no `exit2Position`):
1. Check whether the exit cell (`exitPosition`) and the spawn cell (one step in `exitDirection`) are both empty.
2. If both empty and the queue has remaining items: spawn the next item at the spawn cell, increment `currentIndex`, emit `item_released`.
3. Only one item is released per emitter per turn.

**Behavior — bidirectional pipe** (`exit2Position` present):

A bidirectional pipe has two open exits. Numbers occupy physical **slots** (cells) within the pipe. Initially, `queue[0]` is placed in cell 0 (the exit-1 cell), `queue[1]` in cell 1, and so on. The runtime state is stored in `pipeSlots` — an array of length `pipe_length` (one entry per cell, each `int | null`).

Each turn the pipe runs two phases:

1. **Emit phase:** For each exit, if an item occupies the exit cell and the exit's spawn cell is clear, emit it (place it on the board, set the slot to `null`). Both exits can emit simultaneously.

2. **Move phase:** Each remaining item moves **one step** toward its nearest exit:
   - Distance to exit 1 = cell index; distance to exit 2 = `(pipe_length - 1) - cell index`.
   - Closer to exit 1 → shift one cell toward exit 1 (index − 1).
   - Closer to exit 2 → shift one cell toward exit 2 (index + 1).
   - **Equidistant** (midpoint of an odd-length pipe):
     - If only exit 1 is clear → move toward exit 1.
     - If only exit 2 is clear → move toward exit 2.
     - If **both** clear or both blocked → **stuck**: no movement this turn.
   - An item arriving at an exit cell does **not** emit on the same turn — it exits on the next turn's emit phase.

**Even vs. odd pipe length:** In an even-length pipe every cell has a strictly nearer exit, so the stuck condition never arises. It is exclusive to odd-length pipes.

---

### 2.7 `overlay_cursor`

**Purpose:** Maintain a movable overlay region that `region_transform` operates on.

**Phase:** `action_resolution`

**Events emitted:** `overlay_moved`; `action_vetoed` for a refused no-op or
unsafe carry move

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `size` | `[w, h]` | `[2, 2]` | Overlay dimensions. |
| `moveAction` | string | `"move"` | Action id that moves the overlay. |
| `anchorToAvatar` | boolean | `false` | If `true`, the overlay follows the avatar position. Avatar position = top-left (for 2x2) or center (for 3x3). |
| `boundsConstrained` | boolean | `true` | Whether the overlay must stay fully within the board. |
| `carryLayers` | array of strings | `[]` | Layers whose entities inside the overlay travel with it. Lets the overlay *hold* things — pair it with a `region_transform` `exchange` to pick up and put down. |
| `rejectNoOpMoves` | boolean | `false` | Veto a move that leaves the overlay where it is (clamped at the board edge). The veto leaves state, counters, and undo history unchanged, so a `max_actions` budget is not charged for bumping the edge. |

**Behavior:**
1. On `moveAction`, shift overlay position in the action's direction.
2. If `boundsConstrained`, clamp to board boundaries. A move clamped to where the
   overlay already is changes nothing: with `rejectNoOpMoves` it emits
   `action_vetoed` and costs nothing; otherwise the turn is still spent.
3. If `anchorToAvatar`, overlay tracks avatar position automatically.
4. If the overlay moved, translate every entity inside its old footprint on each
   `carryLayers` layer by the same offset. The carry is atomic: if a carried
   entity would leave the board or overwrite an entity outside the old
   footprint, the whole move is vetoed and nothing changes. Other entities are
   untouched, so a carry layer normally holds nothing anywhere else.
5. Update `state.overlay.position`.
6. Emit `overlay_moved`.

---

### 2.8 `region_transform`

**Purpose:** Apply spatial transformations (rotate, flip, diagonal swap) to cell contents within the overlay region, or exchange two layers' contents inside it.

**Phase:** `action_resolution`

**Events emitted:** `region_transformed`; `cell_exchanged` per cell for `exchange`; `cell_blocked` + `action_vetoed` when an `exchange` `restrict` refuses

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `overlaySystemId` | string | — | Id of the `overlay_cursor` system providing the region. |
| `affectedLayers` | array of strings | `["objects"]` | Which layers are transformed. |
| `emitMotion` | boolean | `false` | For rotate, flip, diagonal swap and cycle_neighbors, emit `tile_moved` events for nonempty sources whose positions change. Preserves kinds and parameters; enables simultaneous renderer movement. Fixed points, empty sources and excluded void pairs emit nothing. Only literal `true` enables it. Exchange is unaffected. |
| `trigger` | object | absent | Optional `{ "layer": "...", "kind": "...", "kinds": [...], "tag": "..." }` guard: the action's `position` must contain the specified kind, one of `kinds`, or the specified `tag` on that layer. Missing, malformed, or nonmatching positions leave the board unchanged. |
| `operations` | object | `{}` | Map of operation name → operation config. |

Each operation:

| Field | Type | Description |
|-------|------|-------------|
| `type` | string | `"rotate"`, `"flip"`, `"diagonal_swap"`, `"exchange"`, or `"cycle_neighbors"`. |
| `action` | string | Action id that triggers this operation. |
| `layers` | `[first, second]` | `exchange` only: the two layers swapped. Ignores `affectedLayers`. |
| `pairs` | object | — | Aggressor kind mapped to one victim kind or a list of victim kinds. |
| `restrict` | object | `exchange` only, optional: `{layer, accepts, checkLayer}` — cells that refuse what would land on them. One refusal vetoes the whole operation. |

Example config:
```json
{
  "overlaySystemId": "overlay",
  "affectedLayers": ["objects"],
  "operations": {
    "rotate": { "type": "rotate", "action": "rotate" },
    "flip": { "type": "flip", "action": "flip" },
    "swap": { "type": "diagonal_swap", "action": "diagonal_swap" }
  }
}
```

**Operation: `cycle_neighbors`**

Permutes the four orthogonal neighbors of the action's `position` clockwise
(left -> top -> right -> bottom -> left). The center and diagonal cells stay
fixed. It needs no overlay; overlapping neighborhoods compose in action order.
A missing/malformed position, out-of-bounds neighbor or void neighbor leaves
the board unchanged. `affectedLayers`, `trigger` and `emitMotion` still apply.

**Operation: `rotate`**

Rotates all cell contents within the overlay.

2×2 clockwise rotation:
```
[0,0] → [1,0]
[1,0] → [1,1]
[1,1] → [0,1]
[0,1] → [0,0]
```

3×3 clockwise (standard matrix rotation): `[x,y] → [size-1-y, x]`

Action params: `{ "rotation": "clockwise" }` or `{ "rotation": "counterclockwise" }`.

**Operation: `flip`**

Mirrors cell contents along an axis.

Vertical flip: `[x, y] → [x, size-1-y]`
Horizontal flip: `[x, y] → [size-1-x, y]`

Action params: `{ "axis": "vertical" }` or `{ "axis": "horizontal" }`.

**Operation: `diagonal_swap`**

Swaps two diagonal corner cells based on direction.

Swap mapping (2×2 overlay at `[ox, oy]`):

| Direction | Cell A | Cell B |
|-----------|--------|--------|
| `up_left` | `[ox+1, oy+1]` (bottom-right) | `[ox, oy]` (top-left) |
| `up_right` | `[ox, oy+1]` (bottom-left) | `[ox+1, oy]` (top-right) |
| `down_left` | `[ox+1, oy]` (top-right) | `[ox, oy+1]` (bottom-left) |
| `down_right` | `[ox, oy]` (top-left) | `[ox+1, oy+1]` (bottom-right) |

**Operation: `exchange`**

Swaps what `layers[0]` and `layers[1]` hold, cell by cell, across the whole
overlay at once. With an overlay whose second layer rides along
(`overlay_cursor.carryLayers`), this is a stamp, a scoop or a crane hold: every
press puts down everything held and picks up everything underneath.

`pairs` translates kinds as they cross, so one piece of content can look
different on each side: `["ink_red", "held_red"]` turns `ink_red` into `held_red`
going up and back into `ink_red` coming down. A `null` side means *nothing*:
`[null, "slot_empty"]` fills a second-layer cell that received nothing with a
visible placeholder, and treats that placeholder as nothing when it crosses back.
Kinds with no pair cross unchanged. Void cells do not exchange.

```json
"press": {
  "type": "exchange",
  "action": "press",
  "layers": ["ink", "pocket"],
  "pairs": [["ink_red", "carried_red"], [null, "pocket_empty"]]
}
```

Each cell where something moved emits `cell_exchanged` with `mode` `lift`,
`drop` or `swap` (see [05_rules.md](05_rules.md#cell_exchanged)). Pressing twice
in the same place restores the board.

`restrict` lets cells refuse what an exchange would put on them. It is checked
for the whole region *before* anything moves: one refusal vetoes the action, so
the other cells do not exchange either, the turn is not spent and no undo entry
is made. `layer` names the layer holding the refusing entities and `accepts`
maps each of their kinds to the kinds it permits; a kind absent from `accepts`
permits everything, and receiving nothing is always permitted. A source kind
whose `pairs` translation is `null` is also conceptual nothing. `checkLayer`
chooses which side of the exchange is inspected (default `layers[0]`).

```json
"press": {
  "type": "exchange",
  "action": "press",
  "layers": ["ink", "pocket"],
  "pairs": [["ink_red", "carried_red"], [null, "pocket_empty"]],
  "restrict": {
    "layer": "restrict",
    "accepts": {"only_red": ["ink_red"]}
  }
}
```

A refused cell emits `cell_blocked` (position, `layer`, the refused `kind` and
the refusing `guardKind`) next to `action_vetoed`, so a theme can flash the cell
that said no. The `action_vetoed` event carries a human-readable `reason` built
from the kinds' display names (`uiName`, else the id with `_` as spaces), one
clause per refused cell joined by `; `, e.g.
`"plate yellow at (1,1) refuses ink blue"`; the benchmark runners show it as the
rejection detail (never in anonymous runs, since it names kinds). Because the whole region is inspected first, a restriction can
never half-apply an exchange, and every legal exchange stays reversible.

**Behavior:**
1. On the configured action, determine the operation type.
2. For rotate/flip: collect all entities within the overlay bounds on affected layers, apply the spatial mapping, reposition.
3. For diagonal_swap: swap the two mapped cells.
4. For exchange: swap the two layers at every overlay cell, translating through `pairs`.
5. Emit the corresponding event.

---

### 2.9 `flood_fill`

**Purpose:** Flood fill from a source position, changing connected same-kind/same-color cells.

**Phase:** `action_resolution`

**Events emitted:** `cells_flooded`

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `floodAction` | string | `"flood"` | Action id that triggers flood fill. |
| `sourcePosition` | string | `"avatar"` | `"avatar"` (avatar position) or `"overlay_center"`. |
| `affectedLayer` | string | `"objects"` | Layer to flood fill on. |
| `matchBy` | string | `"color"` | `"color"` (match entities with same `color` param) or `"kind"` (match same entity kind). |
| `colorCycle` | array of strings | `["red","blue","green","yellow","purple","orange"]` | Color cycle for `matchBy: "color"`. Current color advances to next in cycle. |
| `kindTransform` | object | `{}` | For `matchBy: "kind"`, maps current kind → new kind. |

**Behavior:**
1. On `floodAction`, determine source position.
2. Read the entity at source position on `affectedLayer`.
3. Find all connected cells with the same match criterion (4-directional adjacency).
4. Apply the transformation (advance color in cycle, or transform kind).
5. Emit `cells_flooded`.

---

### 2.10 `anchor_point`

**Purpose:** Maintain a single movable anchor on the board. On the configured action: if no anchor entity exists, place one at the avatar's current position; if one exists, teleport the avatar to the anchor and remove it.

**Phase:** `action_resolution`

**Events emitted:** `avatar_exited`, `avatar_entered` (no `direction` field — `ice_slide` will not trigger a slide after teleport)

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `markerKind` | string | — | **Required.** Entity kind to use as the anchor marker. |
| `markerLayer` | string | — | **Required.** Layer to store the anchor on. Must be declared in the game's `layers` array. |
| `action` | string | — | **Required.** Action id that triggers the toggle. |
| `blockedByTags` | array of strings | `["solid"]` | Tags on the `objects` layer that prevent teleportation to the anchor cell. If a matching entity is present, the teleport is skipped and the anchor remains. |

**Behavior:**
1. On the configured action, scan `markerLayer` for any entity of `markerKind`.
2. If none found: place `markerKind` at the avatar's current cell in `markerLayer`. No events emitted.
3. If found: check the `objects` layer at the marker cell. If any entity there has a `blockedByTags` tag, do nothing.
4. Otherwise: remove the marker, teleport avatar to the marker cell. Emit `avatar_exited` from the old position and `avatar_entered` at the new position (without a `direction` field in the payload).

**Note on ice:** The `avatar_entered` event emitted during teleport intentionally omits `direction`. The `ice_slide` cascade system skips events without a direction, so teleporting onto ice does not trigger a slide. Rules that react to `avatar_entered` (pickup, liquid, etc.) still fire normally since they do not require a direction.

**Reuse:** This system type is game-agnostic. Any game can use it with a different `markerKind`, `markerLayer`, and `action` to implement "save point", "recall beacon", "twin", or similar mechanics.

---

### 2.11 `coupled_actors`

**Purpose:** Move every actor entity on a layer (default `actors`) together, one cell each, in response to a single `move` action — unlike `avatar_navigation`, which moves one avatar. Actors are resolved front-first (the actor closest to the direction of travel resolves first) so a trailing actor can legally "train" into a cell the actor ahead of it just vacated. Optionally claims territory as a side effect of reaching a new cell, tagging the claim with the mover's kind as `ownerKind`.

**Phase:** `action_resolution`

**Events emitted:** `actor_moved`, `actor_entered`, `actor_blocked`, `cell_claimed` (only when `claim` is configured)

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `moveAction` | string | `"move"` | Action id that triggers movement. |
| `directions` | array of strings | all 4 cardinals | Directions the system responds to. |
| `actorLayer` | string | `"actors"` | Layer holding the moving entities. |
| `groundLayer` | string | `"ground"` | Layer checked for wall collisions. |
| `wallTag` | string | `"solid"` | Tag on `groundLayer` that blocks a mover. |
| `directionTransforms` | object | `{}` | Actor kind → direction transform. Kinds not listed use `identity`. Values: `identity`, `invert` (180° reverse), `mirror_x` (flip left/right), `mirror_y` (flip up/down). Unrecognised values are treated as `identity`. |
| `tape` | object | — | Optional. Drives the system from a stored programme instead of from the action's direction. See [Tape-driven stepping](#tape-driven-stepping). |
| `claim` | object | — | Optional. When present, an actor that reaches a new cell also claims it in a territory layer. See below. |
| `excavate` | object | — | Optional. Lets actors cut through terrain that would otherwise block them, backfilling the cell they leave. See [Excavating movers](#excavating-movers). |
| `blockingLayers` | array of strings | `[]` | Other layers whose occupied cells block a mover exactly like another actor — for example a patrol moved by a second, `tape`-driven instance of this system. Read once at the start of the move. Non-string or unknown layer ids are ignored. |
| `rejectNoOpMoves` | boolean | `false` | Veto a move in which no actor changes cell, so pushing every actor into a wall is not a free wait. A vetoed move costs no action and never reaches NPC resolution, so `turn_cycle` clocks and tapes hold still. Read strictly: only the boolean `true` enables it. Ignored when `tape` is set. |

`claim` object:

| Field | Type | Description |
|-------|------|-------------|
| `layer` | string | Territory layer to write claims into. Must be declared in the game's `layers` array. |
| `map` | object | Mover's entity kind → claim-mark entity kind written to `claim.layer`. |
| `overwrite` | object | Optional. Policy for entering a cell that is already owned. Defaults to `{mode: "never"}` — the pre-0.8 behaviour. See [Claim overwrite](#215-claim-overwrite). |

Example config:
```json
{
  "actorLayer": "actors",
  "groundLayer": "ground",
  "directionTransforms": { "mirror": "invert" },
  "claim": {
    "layer": "territory",
    "map": { "runner": "terr_runner", "mirror": "terr_mirror" }
  }
}
```

**Behavior:**
1. On `moveAction` with a direction in `directions`, collect every actor entity on `actorLayer` as `(position, kind)` pairs, and compute each actor's **effective direction** by applying its `directionTransforms` entry to the action's direction.
2. Group actors into **buckets** by effective direction. Buckets resolve in the fixed canonical order `up, down, left, right`. Within a bucket, sort front-first: by the projection of `position` onto that bucket's direction, descending; ties are broken by the other-axis coordinate, then by kind — fully deterministic. When every actor uses `identity` there is exactly one bucket and this is identical to pre-0.8 ordering.
3. Seed the `occupied` set with every actor's current position.
4. For each actor in order: if its target cell is out of bounds, tagged `wallTag` on `groundLayer`, or still in `occupied`, the actor stays and emits `actor_blocked`. Otherwise it moves — `occupied` is updated live (old cell freed, new cell claimed) before the next actor resolves, the actor is relocated on `actorLayer`, and `actor_moved` + `actor_entered` are emitted.
5. If `claim` is configured and the actor moved, apply the claim policy — see [Claim overwrite](#215-claim-overwrite). Claiming applies only to cells reached by a move this turn — never to a blocked actor, and never to an actor's starting cell (seed the level's territory layer directly for those).

**Mirrored actors.** `directionTransforms` lets one input drive actors in different directions at once — mirrored/opposed avatars, tug-of-war pairs, reflection puzzles. Two actors that target each other's cells (a mutual swap) both stay put; this falls out of the live `occupied` set and needs no special case. `actor_moved` / `actor_entered` always report the **action's** direction, not the effective one.

<a name="tape-driven-stepping"></a>
**Tape-driven stepping.** With a `tape` block the system ignores the action's
`direction` and takes each step from a stored programme, so the world advances
on *any* accepted action — the player's turns drive a machine they do not
steer. This overrides both **Behavior** step 1 above (any accepted action can
trigger a step, not only `moveAction`) and the **Mirrored actors** note above
(`actor_moved` / `actor_entered` report the *tape's* chosen direction, not the
triggering action's own direction).

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `program` | array of direction strings | — | The instruction word. Directions outside `directions` are ignored. |
| `cycle` | boolean | `false` | When `true` the programme repeats forever; when `false` the world stops stepping once it is exhausted. Read strictly: only the boolean `true` cycles, so a non-boolean value (e.g. `"cycle": 1`, a JSON typo) behaves as `false` rather than being coerced. |
| `indexVariable` | string | `"tapeIndex"` | Runtime variable holding the next instruction index. |

```json
"tape": { "program": ["right", "right", "down", "left"], "cycle": true }
```

The index lives in a runtime variable, so it is part of the state key: undo,
`previewTurn` and solver deduplication all work with no extra handling. A
cycling programme wraps its index, keeping it bounded by the programme length,
which keeps the joint state space finite for a domain solver. A vetoed turn
cannot leak an advanced index, because the turn engine runs the whole turn on a
working copy and discards it on veto. The index advances before the
`directions` check runs, so a filtered-out instruction still consumes its slot
and produces no movement — the machine ticks regardless. A negative stored
index (for instance from a rule that decrements it) is clamped to 0 rather
than wrapping, so a rewind-past-the-start is inert.

Two taped `coupled_actors` systems both left at the default `indexVariable`
(`"tapeIndex"`) share one counter and each advances it once per turn — give
independent machines their own `actorLayer` **and** their own `indexVariable`,
or they will silently desynchronise from their own programmes.

<a name="excavating-movers"></a>
**Excavating movers.** With an `excavate` block an actor treats terrain it
would normally be blocked by as passable at a price: the target cell is cut
down to `clearedKind`, the actor takes it, and the cell the actor *left* is
backfilled with `backfillKind`.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `diggableTag` | string | `"diggable"` | Tag on `groundLayer` marking terrain a mover excavates instead of being blocked by. |
| `clearedKind` | string | — | **Required.** Kind the excavated cell becomes. |
| `backfillKind` | string | — | Optional. Kind placed in the vacated cell. **Omitted means no backfill** — a pure tunneller that simply removes terrain. |
| `extraDiggableTags` | object | `{}` | Mover kind → additional ground tags that kind may excavate, on top of `diggableTag`. |

```json
"excavate": {
  "diggableTag": "diggable",
  "clearedKind": "floor",
  "backfillKind": "rubble",
  "extraDiggableTags": { "digger_drill": ["diggable_hard"] }
}
```

Resolution, inside the existing per-actor loop:

1. Out of bounds, or a target still occupied by another actor → blocked, as
   without the block.
2. Target carries `wallTag` **and** either `diggableTag` or a tag granted to
   this mover's kind by `extraDiggableTags` → excavated, then entered.
3. Target carries `wallTag` without `diggableTag` → blocked, as without the
   block. Terrain is only diggable if a game opts in by tagging it; the tag
   alone does nothing without an `excavate` block.
4. Target is free ground → an ordinary move. **No backfill** — walking a
   corridor never seals it.
5. After **every** actor has resolved, each pending backfill cell is set to
   `backfillKind` **unless an actor occupies it at end of turn**, in which case
   nothing is placed.

Step 5 is deliberately outside the per-actor loop, and is the reason the block
is worth having: whether a corridor survives depends on whether a *second*
actor ends the turn in the excavator's vacated cell. Games get "one digger
seals the tunnel behind it, two diggers in a train leave it open" out of the
existing front-first ordering with no special case.

Both the cut and the backfill emit `cell_transformed`, the same event
`terrain_edit` emits — discriminate them on `toKind`. When a backfill is
*skipped* because a mover hauled the spoil out, a
[`spoil_hauled`](05_rules.md#spoil_hauled) event fires at that cell instead, so
the corridor surviving is observable rather than being a silent absence.

**Tolerance contract.** A non-object `excavate`, or one whose `clearedKind` is
missing or not a non-empty string, is **inert** — the system behaves exactly
as if the block were absent. A missing or non-string `backfillKind` means no
backfill. A missing or non-string `diggableTag` falls back to `"diggable"`.
Both engines implement precisely this; do not rely on any other coercion.

Note that `backfillKind` is normally a kind that is **not** tagged
`diggableTag`, which is what makes excavation irreversible. Tagging the spoil
diggable is legal and yields a freely re-cuttable medium instead.

**Differently-abled tunnellers.** `extraDiggableTags` grants named mover kinds
additional terrain tags on top of `diggableTag`, which every mover can always
cut. It is purely **additive** — it never narrows what a mover can dig, and a
kind absent from the map behaves exactly as it would with no block at all. The
consequence worth designing around is that one cell becomes a wall for one
mover and a doorway for another, so typed terrain can split a lock-stepped crew
without any blocker being manufactured: an ice-breaker beside a snow-plough, a
battering ram beside a lockpick, a drill rig entering strata a hand crew cannot.

Extending the tolerance contract: a non-object `extraDiggableTags` grants
nothing; an entry whose value is not a list of non-empty strings is ignored for
that kind; an empty list is indistinguishable from an absent entry. Grants are
per-tag, so a mover granted one tag is still blocked by every other undiggable
solid. Both engines implement precisely this; do not rely on any other
coercion.

**Reuse:** Game-agnostic — any game with two or more entities that must move in lock-step (racing, paired agents, tug-of-war mechanics) can use this system; the optional `claim` block is only needed for territory-painting mechanics such as the [`balance` goal](03_levels.md#goals); the optional `tape` block turns the same system into a scripted lock-step mover — a metronome or patrol driven by a stored programme rather than by input; the optional `excavate` block turns movers into tunnellers (mining, snow clearing, ice carving). The three blocks are orthogonal and compose. Because the tape drives every actor on the layer identically, it cannot move only the entities on particular cells (that would be a conveyor, which this is not).

---

### 2.12 `individual_actors`

**Purpose:** Select one actor entity on a layer (default `actors`) and move only that selected actor with a directional action. This is the individual-control counterpart to `coupled_actors`: it keeps actors as data-driven layer entities, supports the same territory-claim side effect, and can optionally enforce per-actor successful-move budgets.

**Phase:** `action_resolution`

**Events emitted:** `actor_selected`, `actor_moved`, `actor_entered`, `actor_blocked`, `actor_reacted` (only when `reactiveKinds` is configured), `cell_claimed` (only when `claim` is configured), `action_vetoed` (when selection/movement is invalid)

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `selectAction` | string | `"tap_cell"` | Action id used to select an actor. The action must carry a `position` param. |
| `moveAction` | string | `"move"` | Action id that moves the selected actor. |
| `directions` | array of strings | all 4 cardinals | Directions the system responds to. |
| `actorLayer` | string | `"actors"` | Layer holding selectable/moving actors. |
| `actorTag` | string | `"actor"` | Tag an entity kind must have to be selectable. |
| `groundLayer` | string | `"ground"` | Layer checked for wall collisions. |
| `wallTag` | string | `"solid"` | Tag on `groundLayer` that blocks a mover. |
| `selectedVariable` | string | `"selectedActorKind"` | Runtime variable storing the currently selected actor kind. |
| `selectedPositionVariable` | string | `"selectedActorPosition"` | Runtime variable storing the selected actor's current `[x, y]` position, so actors of the same kind remain distinguishable. |
| `budgets` | object | — | Optional actor kind → successful move count. When configured, a selected actor at 0 remaining moves cannot move. |
| `budgetVariable` | string | `"actorMovesRemaining"` | Runtime variable storing remaining move budgets. |
| `claim` | object | — | Optional. Same shape and semantics as `coupled_actors.claim`. |
| `reactiveKinds` | object | `{}` | Optional. Actor kind → direction transform, using the same vocabulary as `coupled_actors.directionTransforms` (`identity`, `invert`, `mirror_x`, `mirror_y`). Actors of these kinds are **not** driven by the player: after each successful player move they take one step of their own, derived from the player's direction. See [Reactive actors](#reactive-actors). |

Example config:
```json
{
  "actorLayer": "tokens",
  "selectAction": "select",
  "moveAction": "shift",
  "budgets": { "token": 4 }
}
```

**Behavior:**
1. On `selectAction`, if the tapped cell contains an actor entity, store its kind and position in `selectedVariable` and `selectedPositionVariable`, then emit `actor_selected`. If `budgets` is configured, initialise `budgetVariable` from it the first time an actor is selected.
2. On `moveAction`, reject with `action_vetoed` if no actor is selected, the selected actor is missing, or its remaining budget is 0.
3. Compute the selected actor's target cell. If the target is out of bounds, tagged `wallTag` on `groundLayer`, or occupied by another actor, the actor stays and emits `actor_blocked`.
4. Otherwise relocate only the selected actor, emit `actor_moved` + `actor_entered`, apply the claim policy to the destination cell (see [Claim overwrite](#215-claim-overwrite)), and decrement that actor's remaining budget when budgets are configured.

<a name="reactive-actors"></a>
**Reactive actors (opposition).** `reactiveKinds` turns named kinds into an
*opposition* that answers the player rather than obeying them. After a player
move resolves successfully, each reactive actor computes its own direction by
applying its transform to the **player's** direction — `invert` makes it mirror
the player, so moving left drives it right — and takes one step. Rules:

1. Reactive actors move **only after a successful player step**. A blocked
   attempt costs the player the action but gives the opposition nothing.
2. Resolution matches `coupled_actors`: bucket by effective direction in the
   canonical order `up, down, left, right`, front-first within a bucket, with a
   live `occupied` set. Fully deterministic — the whole turn stays a pure
   function of the player's move, so a solver's branching factor does not grow.
3. A blocked reactive actor simply holds position and emits nothing.
4. Reactive movement emits **`actor_reacted`**, never `actor_moved`. This keeps
   move counters, budgets and rules keyed on player movement unaffected by the
   opposition. A system that should treat a rival's landing as an anchor names
   the event explicitly — e.g. `flank_capture` with
   `"triggerEvents": ["actor_moved", "actor_reacted"]`, which lets the rival
   capture with the same bracket rule the player uses.
5. Reactive actors ignore `budgets`; only the player spends a pool.

**Reuse:** Game-agnostic — any game with multiple layer-entity actors can use it
for tap-to-select movement, squad puzzles, or budgeted routing; `reactiveKinds`
adds deterministic opposition (mirror-chasers, pursuit puzzles, adversarial
capture games) without any per-game engine code.

---

### 2.13 `line_of_sight`

**Purpose:** Detect an unobstructed horizontal or vertical relation between
configured source entities and target entities. The system is read-only:
games use rules to decide whether detection means collection, activation,
attack, communication, or something else.

**Phase:** `cascade_resolution`

**Events emitted:** `line_of_sight_detected`

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `triggerEvents` | array of strings | `["multi_cell_object_moved"]` | Run detection when at least one pending event has a listed type. |
| `sourceLayer` | string | — | Optional ordinary board layer containing source entities. When omitted, sources are selected from `multiCellObjects`. |
| `sourceKinds` | array of strings | `[]` | Optional source kind filter. |
| `sourceTags` | array of strings | `[]` | Optional source tag filter. |
| `sourceRoles` | array of strings | `[]` | Optional `multiCellObjects.params.role` filter. Ignored when `sourceLayer` is set. |
| `targetLayer` | string | `"objects"` | Layer containing candidate target entities. |
| `targetKinds` | array of strings | `[]` | Optional target kind filter. |
| `targetTags` | array of strings | `[]` | Optional target tag filter. |
| `blockingLayers` | array of strings | `["objects"]` | Ordinary layers checked between source and target. |
| `blockingTags` | array of strings | `["solid"]` | Entity tags that block sight. Empty means every entity on `blockingLayers` blocks. |
| `multiCellObjectsBlock` | boolean | `true` | Whether other multi-cell objects block sight and prevent detection of a covered target. |
| `maxMatches` | integer | `1` | Maximum events emitted per cascade pass. A value at or below zero means unlimited. |

**Behavior:**
1. Ignore a cascade pass unless one of its pending events matches `triggerEvents`.
2. Resolve sources from `sourceLayer`, or from `multiCellObjects` when no source layer is configured.
3. Filter sources and targets by their configured kinds, tags, and roles.
4. A source and target match only when they share a row or column, differ in position, and every intermediate cell is clear.
5. Void cells and matching blockers on `blockingLayers` break the sightline. When `multiCellObjectsBlock` is `true`, other multi-cell objects also break the sightline and prevent detection of a covered target.
6. Emit `line_of_sight_detected` without modifying the board or variables. Rules can react with standard effects such as `destroy`, `transform`, `set_variable`, or `increment_variable`.

Example:

```json
{
  "id": "visibility",
  "type": "line_of_sight",
  "config": {
    "triggerEvents": ["multi_cell_object_moved"],
    "sourceRoles": ["observer"],
    "targetLayer": "objects",
    "targetTags": ["signal"],
    "blockingLayers": ["objects"],
    "blockingTags": ["opaque"]
  }
}
```

**Reuse:** The same detector can support remote pickup, lasers, sentries,
line-activation switches, communication links, or visibility puzzles without
embedding any of those effects in the system.

---

### 2.14 `follower_npcs`

**Purpose:** Move autonomous entities once per turn according to a declared,
deterministic step rule. The system owns motion only — reacting to a move is
left to rules and lose conditions.

**Phase:** `npc_resolution` (after the player's action and all cascades have
settled, before goal evaluation)

**Events emitted:** `npc_moved`, `avatar_caught`, `line_of_sight_detected`

A behavior with `requiresLineOfSight` already computes the same relation the
[`line_of_sight`](#213-line_of_sight) system detects, so it publishes it under
the same event name rather than keeping it private. The event fires once per
seeing NPC per turn, and the `frequency` gate does not suppress it — an NPC that
only steps every other turn still reports what it can see on the turns it stands
still, which is what a "this one has noticed you" indicator needs. `kind` is the
literal string `avatar`, since the avatar is not a board entity and has no
entity kind.

`sourcePosition` is where the NPC **ends** the turn, not where it stood when the
check ran, so a beam drawn from it lands on the board the player is looking at
rather than trailing a segment behind a chaser that has already advanced along
that line. The shortened line is a sub-segment of the same unobstructed
sightline, so the report stays true. `sourceId` still names the cell the NPC
started from, matching the `npcId` on that turn's `npc_moved`, so the two events
can be correlated. Behaviors that never test a line (`patrol`, and
`toward_avatar` without `requiresLineOfSight`) emit nothing, because they never
checked.

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `npcTags` | array of strings | `["npc"]` | An entity on the `actors` layer is an NPC when it carries one of these tags. |
| `behaviors` | object | `{}` | Named behavior definitions. An NPC selects one by its `behavior` param; an NPC with no `behavior`, or one naming a missing definition, never moves. |
| `contactVariable` | string | `"caught"` | State variable incremented when a `lethalContact` NPC steps onto the avatar. Pair it with a `variable_threshold` lose condition. |

**Behavior definition fields:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `type` | string | — | `toward_avatar`, `toward_tag`, `toward_color`, `patrol`, or `clockwise`. |
| `frequency` | integer | `1` | Act only when `turnCount % frequency == 0`. The counter is incremented after this phase, so the first turn always acts. The turn counter is not part of the state key, so while an NPC with `frequency > 1` is on the board the system reports that its behaviour depends on the counter (`depends_on_turn_count` / `dependsOnTurnCount`); the benchmark's valid-action probe then counts a turn that only advanced the beat (e.g. an off-beat `wait`) as effectful. |
| `resolutionPriority` | integer | `0` | Must be a JSON integer (fractional numbers, strings, booleans and null are rejected at load). Single NPCs with lower values resolve first; ties use board order. Linked trains resolve before single NPCs independently of this field. |
| `solidBlocking` | boolean | `true` | Whether entities tagged `solid` on the `objects` layer block the NPC. |
| `movementBlockingLayers` | array of strings | `[]` | `solidBlocking` only: extra layers, beyond the hardcoded `objects` layer, also checked for a `solid`-tagged entity that blocks the NPC. Additive — `objects` is always checked regardless of this field, so an empty list (the default) reproduces exactly today's behavior. Lets a level give a `patrol`/`clockwise` NPC an obstacle that blocks only that NPC (a marker on a level-specific layer the avatar never treats as solid), distinct from `requiresLineOfSight`'s own `blockingLayers` field below, which governs sight rather than movement. |
| `targetTag` | string | — | `toward_tag` only: seek the nearest entity with this tag on the `objects` or `markers` layer. |
| `targetColor` | string | — | `toward_color` only: seek the nearest entity whose `color` param matches, on the `objects` or `actors` layer. |
| `requiresLineOfSight` | boolean | `false` | `toward_avatar` only: move only while the avatar is visible, using the same relation [`line_of_sight`](#213-line_of_sight) detects. Losing sight freezes the NPC where it stands. |
| `blockingLayers` | array of strings | `["objects"]` | `requiresLineOfSight` only: layers checked for sight blockers. Governs sight, not movement — distinct from `solidBlocking`'s own `blockingLayers` field above. |
| `blockingTags` | array of strings | `["solid"]` | `requiresLineOfSight` only: tags that break the sightline. Empty means every entity on those layers blocks. |
| `multiCellObjectsBlock` | boolean | `true` | `requiresLineOfSight` only: whether a multi-cell object standing between the NPC and the avatar breaks the sightline. Both systems trace the line through one shared implementation, so this means here exactly what it means for [`line_of_sight`](#213-line_of_sight); the two used to answer differently for the same pair of cells. |
| `lethalContact` | boolean | `false` | Allow the NPC to step onto the avatar. On contact it increments `contactVariable` and emits `avatar_caught`. When `false` the avatar's cell is impassable, so a seeking NPC with no other distance-reducing step stands still and a `patrol` or `clockwise` NPC turns around — which makes the avatar's body a usable, movable blocker. Applies to every behavior, so a patrolling hazard has to declare its lethality rather than inherit it. |
| `gazeParam` | string | — | `toward_avatar` only: entity param to write each turn with the cardinal direction of the avatar while the NPC can see it, or `rest` when it cannot. Pair it with [`spriteParam`](02_game.md#entity-kinds) to give the NPC a per-direction look. Refreshed before the `frequency` gate and whether or not a step happens, since gaze is about seeing rather than moving. A behavior without `requiresLineOfSight` always counts as seeing the avatar, so it never rests. Levels should seed the param to match their opening geometry — the system only writes it during a turn, so the first frame shows whatever the level authored. |

Flutter packs may opt into an avatar sight pulse with
[`avatar.sightPulse`](06_theme.md#additional-avatar-and-feedback-options).
Detection events and rule execution still run every turn.

**Behavior:**
1. Collect NPCs from the `actors` layer in row-major order. Resolve linked
   trains first, in that order, then single NPCs by `resolutionPriority`,
   breaking ties in row-major order. The board is mutated as they resolve,
   so a later NPC sees earlier moves this turn.
2. Skip an NPC whose `frequency` gate does not admit this turn.
3. Compute one candidate step:
   - `toward_avatar`, `toward_tag`, `toward_color` — the first passable cardinal
     step that strictly reduces Manhattan distance to the target, trying the
     dominant axis first (x on ties) and then up, down, left, right.
   - `patrol` — the cell ahead of `facing`; when blocked, reverse `facing` and
     take that cell instead.
   - `clockwise` — the cell ahead of `facing`, rotating `facing` clockwise
     (right → down → left → up) until a passable cell is found.
   Both circuit behaviors write the resulting `facing` back onto the entity, so
   heading is persistent state.
4. A cell is impassable when out of bounds, `void` ground, occupied by another
   NPC's post-move position, blocked by a `solid` object under
   `solidBlocking` (on the `objects` layer, plus any layers named in
   `movementBlockingLayers`), or occupied by the avatar unless `lethalContact` is
   set. Every behavior shares this one test, so passability cannot drift
   between them.
5. Move the NPC and emit `npc_moved`. On lethal contact also bump
   `contactVariable` and emit `avatar_caught`.

Example:

```json
{
  "id": "npcs",
  "type": "follower_npcs",
  "config": {
    "contactVariable": "caught",
    "behaviors": {
      "hunt": {
        "type": "toward_avatar",
        "requiresLineOfSight": true,
        "lethalContact": true,
        "blockingLayers": ["objects", "actors"]
      },
      "sweep": { "type": "patrol", "frequency": 2 }
    }
  }
}
```

**Shafts (linked machines).** An NPC entity carrying a `shaft: "<id>"` param is
part of a *train*: every member steps along its own facing each beat, but the
train resolves as a unit. If any member is blocked, every member flips its facing
and the train tries the reverse; if that is blocked too, the whole train freezes
and every member keeps its original facing, resuming its original direction the
beat the obstruction leaves. Trains resolve before unshafted NPCs, in the board
order of their first members; an NPC with no `shaft` param is unaffected in every
respect.

Members may run at different frequencies: a *geared* train. Each beat, only the
members whose own `frequency` gate opens are probed and step; the rest stay put.
A reversal still turns every member, stepping or not, because facing belongs to
the train. A beat on which no member's gate opens is a no-op, not a freeze.

Members must all use a `patrol` behavior, each `frequency` must be a positive
integer, and no member may stand on another member's traversal line (its row if
it faces left or right, its column if it faces up or down). Every pair is
checked against both members' lines, so board order does not matter. All three
are validated at load and raise.

| config key | type | default | meaning |
|---|---|---|---|
| `shaftSeizeOnLoss` | boolean | `false` | When `true`, a train that loses a member to destruction *seizes*: the survivors never move again. Read strictly — only the boolean `true` enables it. Train sizes are recorded once at load settle, so seizure stays a pure function of the board and adds nothing to the state key. |
| `shaftStatusVariablePrefix` | string | — | When a non-empty string, every train sized at load publishes a [derived](#execution-phases) status variable `<prefix><shaft id>`: `0` **running**, `1` **held**, `2` **seized**. Omit it and no variable is written. |

**Shaft status.** Integers rather than words so a numeric readout can show them;
a readout label should carry the legend. The status is read from the settled
board after every turn (and at load), never from what happened during the beat,
so it is a pure function of the board:

- **seized** — `shaftSeizeOnLoss` is on and the train has fewer living members
  than its load-time size, or no member is left at all. Because it is read after
  the floor settles, it shows on the very turn a member is lost — even though
  the survivors took their own last step that turn.
- **held** — the train is pinned where it stands: probing every living member
  (whatever its `frequency`) against the board as it is, with every machine in
  its current cell, neither the forward nor the reversed direction is open. The
  avatar blocks exactly as it does on a beat. It is the answer to "would the
  train move if nothing else changed?" — a train you are holding reads held, and
  running again the turn you step away, which is when it next moves.
- **running** — otherwise.

A status that recorded *this beat's* outcome ("the train froze") would not be a
function of the board — the same board is reached both by a train that froze in
place and by one that stepped into that place — and would split solver states.

```json
{"position": [3, 2], "kind": "carriage", "behavior": "carriage_line", "facing": "right", "shaft": "a"}
```

A shaft is the only way for the player's body to reach a machine it cannot
touch: blocking the member within reach turns or freezes every other member,
wherever they are on the board.

**Reuse:** guards, chasers, patrols, scripted hazards, and creatures that seek a
resource rather than the player. Sight-gated motion makes the avatar's position
the only control channel, so an NPC can be steered rather than merely avoided.

> **Blocking the avatar.** An NPC is on the `actors` layer, which
> [`avatar_navigation`](#21-avatar_navigation) does not consult by default. To
> stop the player from walking through an NPC, tag the NPC `solid` and set
> `solidLayers: ["objects", "actors"]` on the navigation system.

---

### 2.15 Claim overwrite

Shared by `coupled_actors` and `individual_actors` — both resolve claims identically.

`claim.overwrite` object:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `mode` | string | `"never"` | `never` — an owned cell is never repainted (pre-0.8 behaviour). `always` — the last visitor owns every cell. `tagged` — the last visitor owns only cells carrying `tag`. |
| `tag` | string | — | Required when `mode` is `"tagged"`. |
| `layer` | string | the system's `groundLayer` | Layer checked for `tag`. |

**Resolution, in order:**
1. No `claim` block, or no `claim.map` entry for the mover's kind → nothing happens.
2. Destination already owned **by the mover's own kind** → nothing happens, **no event**. Re-entering your own territory is never a re-claim, under any policy.
3. Destination unowned → claimed; emits `cell_claimed`.
4. Destination owned by another kind, and the policy allows overwriting it → repainted; emits `cell_claimed`.
5. Destination owned by another kind, and the policy does not → untouched, no event. The mover passes over it freely: a **transit**.

```json
"claim": {
  "layer": "territory",
  "map": { "runner": "terr_runner", "mirror": "terr_mirror" },
  "overwrite": { "mode": "tagged", "tag": "contested" }
}
```

**Design note.** `never` and `tagged` differ in a way worth planning around: under `never`, owned ground is a free corridor — a mover crosses it without taking it. Tagged ground is the opposite: it **cannot be crossed without taking it**, since every entry repaints. A game can therefore use the tag to mark ground that costs ownership to traverse.

**Interaction with the balance lose conditions.** Both `balance_unreachable` and `balance_budget_exhausted` treat an owner past its equal share as terminal, which is only true while claims are permanent. When the current board carries repaintable cells, the engine suppresses that over-claim test in both conditions rather than report a false loss — see [03_levels.md](03_levels.md#lose-conditions).

---

### 2.15 `flank_capture`

**Purpose:** Reversi/Othello-style bracket capture, applied after an actor
moves. A straight run of one piece kind that ends up bracketed between two of
the opposing kind (or a terminating wall) is flipped to the bracketing kind.
Two `pairs` entries make the rule cut both ways: an aggressor bracketing a run
of its victim **captures** it, and a run of that same aggressor bracketed by the
victim is **flipped back** — the piece that just moved included. The system
transforms the board directly; it does not require rules.

**Phase:** `cascade_resolution`, event-triggered (like [`line_of_sight`](#213-line_of_sight)).

**Events emitted:** `cell_transformed` (one per flipped cell).

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `pieceLayer` | string | `"pieces"` | Layer holding the flippable pieces. |
| `pairs` | object | — | Aggressor kind mapped to one victim kind or a list of victim kinds. |
| `order` | array of strings | keys of `pairs` | Pass order; the first writer wins when passes target the same cell. |
| `directions` | array of strings | all 4 cardinals | Which axes are scanned: any of `left`/`right` scans the **row** through the moved cell; any of `up`/`down` scans the **column**. |
| `wallTerminates` | boolean | `true` | Whether a wall may serve as a bracket terminal. |
| `wallLayer` | string | `"ground"` | Layer checked for wall terminals. |
| `wallTag` | string | `"solid"` | Tag that marks a wall terminal on `wallLayer`. |
| `terminalKinds` | object | `{}` | Optional extra terminal kinds for each aggressor. |
| `triggerEvents` | array of strings | `["actor_moved"]` | Events whose `position` (the mover's destination) anchors a capture pass. |

**Behavior (per move):**
1. Ignore the cascade pass unless one of its pending events matches
   `triggerEvents`. Collect the destination cell **B** of each matching event.
2. Take a **single snapshot** of `pieceLayer`. Every pass below reads this
   pre-flip snapshot.
3. For each aggressor `K` in `order` (victim `V = pairs[K]`), and each `B`, scan
   the full row and/or column through `B` (per `directions`). On each line, find
   every **maximal run of `V`** that is
   - **bracketed** on both ends by a `K` piece (snapshot) or, when
     `wallTerminates`, a wall — the **board edge is never a terminal**; and
   - **anchored to the mover**: `B` lies inside the run, or `B` is one of the
     two bracketing terminals.

   Flip every cell of such a run to `K` and emit `cell_transformed`.
4. Because all passes read the one snapshot, a cell never flips twice per move
   and the passes never observe each other's fresh cells. In particular a victim
   captured this move still counts as a terminal for a later pass — the elegant,
   deterministic "single snapshot, possess-then-expose" rule; a solver must
   mirror it bit-for-bit.

Anchoring keeps captures tied to the move that caused them: a run sitting
between two walls is not silently flipped the first time an unrelated piece
happens onto its row. The mover is automatically a **terminal** in the capture
pass and a **member of the run** in the flip-back pass, so both directions fall
out of the same rule.

**Multiple victim kinds.** Each configured victim kind is scanned separately. Mixed-kind runs do not qualify. If passes overlap, the first entry in `order` that targets a cell determines its new kind.

**Reuse:** Any game with two opposing piece kinds that flip on a straight-line
bracket — Reversi/Othello puzzles, contagion-by-flanking, tug-of-war captures —
uses it by naming its own `pairs` and `pieceLayer`.

---

### 2.16 `support_collapse`

**Purpose:** Cells that lose their connection to a support root fall as rigid
components. A structure is held up by cells tagged as roots; after any cell is
removed, every maximal group of member cells that can no longer reach a root is
an orphan and falls, keeping its exact shape.

**Phase:** `action_resolution` (the sever verb), `cascade_resolution`
(event-driven recompute) and `npc_resolution` (fuses and strain, only when
`fuse` or `strain` is set)

**Events emitted:** `cell_cleared`, `object_settled`, `variable_changed`,
`action_vetoed`, and with `fuse` or `switches` set, `cell_transformed`

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `layer` | string | `"ground"` | Layer holding the structure. |
| `severAction` | string | — | Action id that removes a cell adjacent to the avatar. Omit for a purely event-driven collapse. |
| `severableTags` | array of strings | `["severable"]` | Tags a cell must carry to be removable by the sever action. |
| `rootTags` | array of strings | `["support_root"]` | Cells that are always supported. |
| `memberTags` | array of strings | `["supported"]` | Cells that participate in the support graph. |
| `connectivity` | string | `"orthogonal"` | `"orthogonal"` or `"diagonal"`. |
| `direction` | string | `"down"` | Direction orphaned components fall. |
| `restLayers` | array of strings | `[layer]` | Layers checked for what stops a falling component. |
| `restTags` | array of strings | `["solid"]` | Tags on `restLayers` that stop a falling component. |
| `settleTransform` | object | `{}` | Kind→kind map applied to each cell when its component comes to rest. |
| `deflect` | object | `{}` | Map of tag → direction. A component blocked by cells carrying one of these tags steps one cell in the mapped direction instead of resting, then carries on falling. Empty disables deflection. |
| `carryAvatar` | boolean | `true` | Whether the avatar rides the component it is standing on. |
| `avatarFellVariable` | string | — | Variable incremented when the avatar rides a component down. Pair with a [`variable_threshold`](03_levels.md#variable_threshold) lose condition. |
| `triggerEvents` | array of strings | `[]` | Event types that trigger a cascade-phase recompute. Empty disables the cascade path. |
| `strain` | object | — | Load limits. Omit to disable. See [Strain](#strain) below. |
| `fuse` | object | — | Cells that burn away on a delay. Omit to disable. See [Fuses](#fuse) below. |
| `switches` | object | — | Load-operated cells: plates that change linked cells while weighted. Omit to disable. See [Switches](#switches) below. |

**Behavior:**
1. On the sever action, resolve the target cell. The action may name it either
   as a `position` param (a tapped cell, which must be orthogonally adjacent to
   the actor) or as a `direction` param (one step from the actor). Reject with
   `action_vetoed` if the target is out of bounds, holds nothing on `layer`, or
   carries no `severableTags` tag. A vetoed action does not count as a move.
2. Remove the target cell and emit `cell_cleared`.
3. BFS the supported set from every `rootTags` cell through `memberTags` cells
   using `connectivity`.
4. Every maximal connected group of member cells outside the supported set is an
   orphan component.
5. Lift every orphan cell off the board, so a component is never blocked by the
   hole it is falling out of, nor by a component that has not fallen yet.
6. Resolve components one at a time, the one furthest along `direction` first
   (ties broken by lowest `x`, then lowest `y`), writing each back to the board
   as soon as it comes to rest. Ordering them this way is what makes the result
   deterministic: every component that could block another has already landed
   by the time the other is resolved.
   - A component steps in `direction` while nothing blocks it. It is blocked
     when a destination cell holds an entity carrying a `restTags` tag on a
     `restLayers` layer.
   - Leaving the board does **not** block. A component whose cells have all left
     the board is destroyed.
   - **Deflection.** When `deflect` is non-empty and the component is blocked,
     the blocking kinds decide what happens next. If every blocker carries a
     `deflect` tag and they all map to the same direction, the component steps
     one cell that way and carries on falling. If any blocker carries no
     `deflect` tag, or the blockers disagree, the component rests. The sideways
     step is refused — and the component rests — when a destination cell is out
     of bounds or holds a `restTags` entity.
   - A component may deflect **at most once per lane**, and must travel one cell
     along `direction` before it may deflect again. Without this, two ramps
     facing each other would trade a component back and forth forever.
7. Apply `settleTransform` to each landed cell and emit `object_settled` per
   cell.
8. If `carryAvatar` and the avatar stood on an orphan, move it with the
   component and increment `avatarFellVariable`.

**Clearing on an `exactly_one` layer** writes that layer's declared `default`
kind, not an empty cell.

<a id="strain"></a>
**Strain (load limits).** With `strain` set, cells carrying one of its tags have
a load limit and give way on their own when it is exceeded for long enough:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `tags` | array of strings | `["load_limited"]` | Cells with a load limit. They are ordinary structure otherwise (normally also `memberTags`; a root may carry one too). Leave them out of `severableTags` to make strain the only way to remove them. |
| `capacityParam` | string | `"capacity"` | Instance param holding the limit. A cell without an integer value here has no limit. |
| `enduranceParam` | string | `"endurance"` | Instance param holding the turns of overload the cell can still take. Written back as it wears. |
| `endurance` | integer | `0` | Endurance for cells that do not set `enduranceParam`. |

- **Load.** A cell's load is the number of member cells that are supported now
  but would not be if that cell were removed — everything that hangs *only*
  through it. Cells sharing a load carry none of it between them: two supports
  under one span each carry 0 until the other is gone.
- **Wear.** Once per accepted turn, in `npc_resolution`, every load-limited cell
  whose load exceeds its capacity loses 1 endurance (never below 0). Walking,
  waiting and cutting elsewhere all count; a vetoed action does not. Wear is
  permanent: taking the load off stops it but restores nothing.
- **Failure.** Then every overloaded cell at 0 endurance fails at once: it is
  removed (emitting `cell_cleared`), the structure collapses exactly as after a
  sever, and loads are recomputed. This repeats, without further wear, until
  nothing else fails — so a cell already at 0 gives way in the same turn a
  failure overloads it, while a cell with endurance left only starts counting.
  Failures in one pass are resolved in row-major order.
- An avatar standing on a cell that fails falls with it: `avatarFellVariable` is
  incremented, like riding a component down.
- Rules see the resulting `cell_cleared` / `object_settled` events in the pass
  that follows NPC resolution.
- **Observation.** Named-mode text observations get a status block listing
  every load-limited cell with its capacity and remaining endurance. Pair the
  kind with `symbolParam` on the capacity so anonymous mode shows the limit too,
  and with a `{capacity}_{endurance}` sprite path (see
  [`spriteParam`](02_game.md#entity-kinds)) so the board shows both.

```json
"strain": {
  "tags": ["load_limited"],
  "capacityParam": "capacity",
  "enduranceParam": "endurance",
  "endurance": 3
}
```

Example:

```json
{
  "id": "collapse",
  "type": "support_collapse",
  "config": {
    "layer": "ground",
    "severAction": "cut",
    "severableTags": ["severable"],
    "rootTags": ["support_root"],
    "memberTags": ["supported"],
    "direction": "down",
    "restLayers": ["ground"],
    "restTags": ["solid"],
    "settleTransform": { "hull": "wreck", "pod": "pod_settled" },
    "deflect": { "slope_left": "left", "slope_right": "right" },
    "carryAvatar": true,
    "avatarFellVariable": "wrecked"
  }
}
```

<a id="fuse"></a>
**Fuses (delayed severing).** With `fuse` set, severing certain cells lights
them instead of removing them, and a lit cell burns away later, lighting its
neighbours as it goes:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `ignite` | object | `{}` | Map of unlit kind → lit kind. A cell of an unlit kind is lit (transformed to its lit kind) when severed, or when a neighbouring lit cell burns. Both kinds are normally `memberTags` structure; leave the lit kind out of `severableTags`. |
| `delayParam` | string | `"delay"` | Instance param on a lit cell holding the turns left before it burns. |
| `delay` | integer | `1` | Delay given to a cell lit by the sever action. |

- **Lighting.** The sever action on an `ignite` kind transforms the cell to its
  lit kind with `delay` and emits `cell_transformed`. Nothing is removed, so
  nothing collapses.
- **Burning.** Once per accepted turn, at the start of `npc_resolution` (before
  strain), every lit cell with a delay above 0 loses 1. Every lit cell already at
  0 burns: it is removed (`cell_cleared`), and every `ignite` cell touching it
  (by `connectivity`) is lit with delay 0, emitting `cell_transformed`. Cells lit
  this way burn on the next turn, not this one, so a run burns one cell per turn
  and a fork burns both branches together. Then the structure collapses once.
- With the default `delay` of 1, a cell lit on turn *t* burns at the end of turn
  *t*+1, and the *n*th cell of a run at the end of turn *t*+*n*.
- A lit cell is still structure until it burns: it holds, carries load and can
  be stood on. An avatar standing on a cell when it burns falls
  (`avatarFellVariable` is incremented). A lit cell that falls is settled like
  any other (`settleTransform`) and burns only if it is still a lit kind.
- Strain wear in the same turn sees the board after the burn, so a burn that
  hands a load to a load-limited cell costs it endurance that same turn.
- **Observation.** Named-mode text observations list every lit cell with the
  number of turns until it burns.

```json
"fuse": { "ignite": { "fuse": "fuse_lit" }, "delay": 1 }
```

<a id="switches"></a>
**Switches (load-operated cells).** With `switches` set, plates change other
cells while something rests on them:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `plateLayer` | string | `layer` | Layer holding the plates. |
| `plateTags` | array of strings | `["plate"]` | Tags marking a plate. |
| `pressLayers` | array of strings | `[layer]` | Layers checked for what is on a plate. |
| `pressTags` | array of strings | `["solid"]` | A plate is pressed while a cell carrying one of these tags sits on its position in a `pressLayers` layer. |
| `switchLayer` | string | `layer` | Layer holding the switched cells. |
| `channelParam` | string | `"channel"` | Instance param linking plates to switched cells. Cells and plates without it share the `null` channel. |
| `pressed` | object | `{}` | Map of released kind → pressed kind. It must be one-to-one, and no kind may appear as both a released and a pressed kind, so a released cell always returns to the kind it was; both engines reject other maps. |

- **Rule.** A channel is pressed while any of its plates is pressed. Every cell
  on `switchLayer` whose kind is a key of `pressed` and whose channel is
  pressed takes the mapped kind; every cell of a mapped kind whose channel is
  not pressed reverts. Each change emits `cell_transformed`; params are kept.
- **When.** Switches update at the start of every collapse (so a cut, a burn or
  a strain failure that empties a plate releases it at once), and again after
  each falling component lands, before the next component is resolved. Since
  components are resolved furthest along the fall direction first, one release
  can drop a weight onto a plate and route a higher piece through the switched
  cell in the same turn.
- **Switched supports (cascades).** A mapped kind may change whether a cell is
  a support root (`rootTags`) or a member (`memberTags`). An example is a clamp
  that lets go while its plate is pressed:
  `"pressed": { "clamp": "clamp_open" }`, where only `clamp` is a root. When a
  collapse pass switches such a cell, the collapse runs another pass, and
  repeats until a pass changes no support. Everything the opened clamp held
  falls in the same turn, and its landing can press further plates. Within a
  pass, components land lowest first as above. The passes are bounded by the
  board area. A clamp whose plates are all released again becomes a root again
  and holds whatever is still attached to it; pieces that already fell stay
  down. Keep the open kind solid if pieces could otherwise come to rest in its
  cell.
- Anything satisfying `pressTags` presses, settled or still standing: structure
  hanging or standing in a plate cell presses it until it is removed.
- Levels must start consistent: the update runs only when something changes,
  so a level whose switched cells disagree with its plates is corrected at the
  first collapse, not at load.
- **Observation.** Named-mode text observations list every plate (pressed or
  empty) and every switched cell with its channel.

```json
"switches": {
  "plateLayer": "ground", "pressLayers": ["objects"],
  "pressed": { "diverter_left": "diverter_right" }
}
```

**Reuse:** `severAction` is optional, so the collapse half stands alone for any
game where rules or other systems remove cells. Suits hanging structures,
crumbling bridges, calving ice shelves, mining a ceiling, or any "cut the
support" mechanic. Without `deflect`, gravity is a straight translation: with
`direction: "down"` a cell's column never changes, only how far it falls.
`deflect` relaxes exactly that, and only at obstructions — a component never
changes lane in free fall. `strain` turns time into a second way to cut: a
structure can be made to fail by loading it rather than by touching it, which
suits sagging bridges, overloaded shelves, or ice that holds only so much.
`fuse` is a cut on a timer: burning ropes, fuse cords, thawing ice bridges, or
anything the player sets going now that gives way later, somewhere else. `switches`
lets the falling structure operate the level: weighted plates that turn
chutes, open gates or swap tiles while loaded.

---

### 2.17 `terrain_skip`

**Purpose:** Transport an actor across a contiguous block of tagged terrain in one step. When an actor steps onto a cell carrying `terrainTag`, it is immediately moved to the first non-terrain cell beyond the far edge of that region in the direction of travel. No additional events are emitted, so trail/budget rules do not fire a second time for the transit.

**Phase:** `cascade_resolution`, triggered by `actor_entered` events.

**Events emitted:** none (actor is relocated silently)

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `terrainTag` | string | `"water"` | Ground tag identifying the terrain to skip. |
| `groundLayer` | string | `"ground"` | Layer checked for `terrainTag`. |
| `actorLayer` | string | — | Layer holding the moving actors. |
| `actorPositionVariable` | string | — | Runtime variable updated to the actor's new position after transport. |
| `exitPortal` | object | — | When set, chains the transport through a `portals`-system portal found sitting on the exit cell: `{ "tags": ["teleport"], "matchKey": "channel" }`. Needed because this system's relocation is silent (no `actor_entered` fires for the exit cell), so the `portals` system can never see a landing there on its own — without this, an actor whose water-skip exit happens to be a portal tile gets stranded on it instead of teleporting through. |

**Behavior:**
1. On `actor_entered`, check whether the actor's new position carries `terrainTag` on `groundLayer`.
2. Walk forward in the movement direction through all contiguous `terrainTag` cells in the same row/column.
3. Exit position = one step beyond the last terrain cell in that direction.
4. Validate exit: in-bounds, not void, `groundLayer` cell is walkable, `actorLayer` cell is empty.
5. If valid: relocate actor to exit, update `actorPositionVariable`. If invalid: do nothing (actor remains on terrain). If `exitPortal` is configured and the exit cell carries a matching portal tag, the final position is instead the paired portal (same kind, matching `exitPortal.matchKey` value) — exit-hazard/exit-food checks then run against that final position, not the portal tile itself.

The entry move still costs the normal trail/budget (rules fire for the `actor_entered` that lands the actor on terrain). Add a `not: position_has_tag` guard to trail rules to make the transport fully free if desired.

**Example config:**
```json
{
  "id": "water_mover",
  "type": "terrain_skip",
  "config": {
    "terrainTag": "water",
    "groundLayer": "ground",
    "actorLayer": "snakes",
    "actorPositionVariable": "selectedSnakePosition",
    "exitPortal": { "tags": ["teleport"], "matchKey": "channel" }
  }
}
```

**Reuse:** Game-agnostic — any game with lanes, current channels, slip-streams, or wormhole corridors can use it. The `terrainTag` field distinguishes different terrain types within the same game, and the system fires once per cascade pass so chained transports resolve cleanly across multiple passes.

---

### 2.18 `terrain_edit`

**Purpose:** Consume a position-carrying action and write one entity kind onto
a layer, optionally spending from a runtime budget. This is the generic hook
for player-driven terrain change — the rules engine cannot express it, because
there is no "player acted at position" event.

**Phase:** `action_resolution`

**Events emitted:** `cell_transformed`

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `action` | string | `"place"` | Action id consumed. Must declare a `position` param, unless `positionVariable` is set. |
| `layer` | string | — | **Required.** Layer written to. |
| `kind` | string | — | **Required.** Entity kind written. |
| `fromKind` | string | — | Optional. The target cell must currently hold exactly this kind, or the edit is refused. |
| `budgetVariable` | string | — | Optional. Runtime variable that must be greater than zero; decremented on a successful edit. |
| `positionVariable` | string | — | Optional. When the action carries no `position` param, read the target cell from this runtime variable instead — lets a zero-param button act on whatever a prior position-carrying action (e.g. `tap_cell`, or `beam`'s `selectedCellVariable`) last recorded. |

Example config:
```json
{
  "action": "place_wall",
  "layer": "ground",
  "kind": "wall",
  "fromKind": "empty",
  "budgetVariable": "walls"
}
```

**Behavior:**
1. Ignore any action whose id is not `action`.
2. Read the `position` param; if it is missing and `positionVariable` is set, read that runtime variable instead. Ignore the action if the resolved position is missing, malformed, or out of bounds — a malformed position (a non-numeric element, a non-finite number, a too-short list) is refused, never raised.
3. If `budgetVariable` is set and its value is zero or less, refuse.
4. If `fromKind` is set and the target cell does not hold exactly that kind, refuse.
5. Otherwise write `kind` to `layer` at that cell, decrement the budget when
   configured, and emit `cell_transformed`. A refused edit mutates nothing and
   emits nothing — it is a wasted turn, not a vetoed one.

**Reuse:** Game-agnostic — any pack where the player places, paves, blocks or
marks a cell.

---

### 2.19 `sonar`

**Purpose:** Write a distance reading per source entity kind into
`state.variables` every turn — for each source, the distance to its paired (or
nearest) target entity. The system is **read-only with respect to the board**:
it mutates variables and nothing else.

This is the generic hook for "warmer/colder" sensing. A game can hide the
target layer from the player and let them locate it by moving and reading
(exploration by triangulation), or use the same reading as a proximity alarm,
a heat-seeker, or a scoring input.

**Phase:** `npc_resolution` — the last phase that runs unconditionally for
every system on every turn, after action, movement and cascade resolution have
settled the board and before goal evaluation. A reading therefore always
describes the board the player is looking at when the turn ends.

**Events emitted:** none.

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `sourceLayer` | string | `"actors"` | Layer whose entities take readings. |
| `targetLayer` | string | — | **Required.** Layer holding the sensed entities. |
| `pairing` | object | — | Optional. Source kind → target kind. Omitted: each source reads the *nearest* target of any kind. Present: a source kind that is **not a key** is not sensed by this instance at all. |
| `metric` | string | `"manhattan"` | Reserved for future distance functions. Only `manhattan` is implemented. |
| `variablePrefix` | string | `"echo_"` | The reading for source kind `k` is written to `variablePrefix + k`. |
| `aggregate` | string | — | Optional. `"sum"`, `"min"` or `"max"`. Writes one combined reading for the whole source layer instead of one variable per source kind. Any other value behaves as absent. |
| `aggregateVariable` | string | `variablePrefix + "total"` | Variable receiving the combined reading. Only consulted when `aggregate` is set. |

```json
{
  "id": "echo",
  "type": "sonar",
  "config": {
    "sourceLayer": "actors",
    "targetLayer": "seams",
    "pairing": { "digger_a": "seam_a", "digger_b": "seam_b" }
  }
}
```

**Behavior:**
1. For each entity on `sourceLayer`, select candidate targets on
   `targetLayer` — filtered to `pairing[sourceKind]` when `pairing` is set,
   otherwise all targets.
2. Compute the Manhattan distance to the nearest candidate.
3. Write it to `state.variables[variablePrefix + sourceKind]`.

**Pairing scopes the instance.** When `pairing` is present, a source whose kind
is not one of its keys is skipped entirely — no variable is written for it, and
it contributes nothing to an aggregate. This is what lets **two `sonar`
instances share one source layer**, each sensing only its own kinds; without
it the second instance would sense the first's sources against whatever target
happened to be nearest. A pairing omitted altogether still means
nearest-of-any-kind for every source.

**Aggregate mode.** When `aggregate` is set, steps 1–2 run unchanged but the
per-source distances are reduced to a single value written to
`aggregateVariable`; no per-kind variables are written by that instance. A pack
wanting both surfaces declares two `sonar` instances.

This turns N independent readings into one equation in N unknowns. Under
lockstep movement — every source stepping together — consecutive readings are
redundant and the system never closes, so an aggregate gauge only yields
information on turns where the sources *split*: some blocked, some moving.
Packs using it for deduction must supply that asymmetry through terrain; a
gauge over sources that always move together is unsolvable by reasoning.

```json
{
  "id": "crew_gauge",
  "type": "sonar",
  "config": {
    "sourceLayer": "actors",
    "targetLayer": "seams",
    "pairing": { "digger_d": "hidden_seam_d", "digger_e": "hidden_seam_e" },
    "aggregate": "sum",
    "aggregateVariable": "echo_total"
  }
}
```

**The reading ignores terrain completely.** It reports how far, never how to
get there — routing around walls remains the player's problem. Games relying
on this gap should pin it with a test.

**Why variables and not events.** Readings live in `state.variables`, so they
are inside `to_key()` and undo, `previewTurn` and solver deduplication work
with no extra handling. Because a reading is a pure function of board state it
adds no new state distinctions and cannot inflate a solver's search space.

**Tolerance contract.** A missing or non-string `targetLayer` makes the system
**inert** — it writes nothing at all. A non-object `pairing` is treated as
absent, selecting nearest-of-any-kind mode. A `metric` other than
`"manhattan"` falls back to `"manhattan"` rather than raising. A non-string
`variablePrefix` falls back to `"echo_"`. An `aggregate` other than `"sum"`,
`"min"` or `"max"` is treated as absent, selecting per-kind mode. A non-string
or empty `aggregateVariable` falls back to `variablePrefix + "total"`. Under
`sum`, a single source without a target makes the whole reading `-1` — a
partial sum is numerically indistinguishable from a real one and would silently
corrupt a player's deduction. Under `min` and `max`, target-less sources are
skipped and the result is `-1` only when no source has a target. An empty
source layer reads `-1`; a *missing* source layer leaves the system inert. Both
engines implement precisely this; do not rely on any other coercion.

**No target reads `-1`,** rather than leaving the variable unwritten, so a
level can never read a stale value from a previous turn. Two source entities
sharing a kind write the same variable and the value is the **minimum** over
them, so the result does not depend on iteration order.

**Hiding the target layer** is a presentation concern and lives outside this
system: give the target entity kinds a `display` of type `none` (see
[02_game.md](02_game.md)) so they occupy state without being drawn.

**Reuse:** Game-agnostic. Any pack can point it at any layer pair — hidden
objectives, pursuit distance, "hot and cold" hint systems, or a scoring signal
— without new code.

---

### 2.20 `elastic_block`

**Purpose:** Control one rectangular `multiCellObject` whose footprint expands
to the next obstacle or collapses against the obstructed edge. The object always
remains a solid axis-aligned rectangle.

**Phase:** `action_resolution`

**Events emitted:** `elastic_block_inflated`, `elastic_block_collapsed`,
`object_pushed`, `target_completed`, `target_consumed`, `cell_cleared`,
`cell_transformed`, `variable_changed`, `action_vetoed`

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `objectKind` | string | `"elastic_block"` | Kind of the single `multiCellObject` controlled by the system. Exactly one matching rectangular object must exist. |
| `moveAction` | string | `"move"` | Action id that carries the direction press. |
| `directions` | array of strings | `["up","down","left","right"]` | Directions accepted from `moveAction`. |
| `inflateMode` | string | `"to_obstacle"` | `"to_obstacle"` repeats until the next whole line is blocked; `"single_step"` adds at most one line. |
| `collapseWhenBlocked` | boolean | `true` | Collapse toward the obstructed leading edge when the first new line cannot be entered. |
| `collapseThickness` | integer | `1` | Thickness retained along the pressed axis after a collapse. Values below 1 are treated as 1. |
| `rejectNoOpMoves` | boolean | `true` | Veto a blocked press that cannot collapse. The veto leaves state, counters, and undo history unchanged. |
| `groundLayer` | string | `"ground"` | Layer checked for ground validity. |
| `validGroundTags` | array of strings | `["walkable"]` | At least one required tag on every new block or pushed-object ground cell. |
| `blockingLayers` | array of strings | `["objects"]` | Layers checked for solid obstacles and pushable entities. |
| `blockingTags` | array of strings | `["solid"]` | Tags identifying blockers on `blockingLayers`. |
| `pushableTags` | array of strings | `["pushable"]` | Tags identifying blockers that the advancing face may push. |
| `chainPush` | boolean | `false` | Allow aligned pushable entities to move together as a chain. |
| `chainPushableTags` | array of strings | value of `pushableTags` | Tags required for every entity participating in a chain push. A pushable without one of these tags can still be pushed by itself. |
| `targetLayer` | string | `"markers"` | Default layer containing target marker kinds. |
| `targets` | array | `[]` | Target definitions described below. Empty disables target tracking and board mutation. |
| `completedTargetIdsVariable` | string | `"completedTargetIds"` | Sorted list of target ids that have matched exactly. |
| `consumedTargetIdsVariable` | string | `"consumedTargetIds"` | Sorted list of completed targets whose rectangle has subsequently been fully vacated. |
| `completedTargetsVariable` | string | `"completedTargetCount"` | Number of completed targets. Pair with a `variable_threshold` goal. |

Each `targets` entry has this form:

```json
{
  "id": "forge",
  "markerKind": "target_forge",
  "onLeave": "wall",
  "wallKind": "wall"
}
```

`id` defaults to `markerKind`. All cells of `markerKind` on `targetLayer` (or
the entry's optional `markerLayer`) form that target. They must be one solid
rectangle. `onLeave` is `"none"`, `"void"`, or `"wall"`; the latter two use
`voidKind`/`groundLayer` or `wallKind`/`wallLayer`, defaulting to
`void`/`ground` and `wall`/`objects`.

**Behavior:**

1. Resolve the one `multiCellObject` whose kind equals `objectKind`. Veto the
   action when it is missing, duplicated, non-rectangular, or the direction is
   invalid.
2. Build the complete one-cell line beyond the pressed edge. A line is
   enterable only when every cell is in bounds, has valid ground, contains no
   other multi-cell object, and contains no unpushable blocker.
3. A pushable blocker is enterable only when its next cell in the pressed
   direction independently passes the same ground and collision checks. Two
   aligned pushables jam when `chainPush` is false. When it is true, the entire
   aligned chain moves only if every member matches `chainPushableTags` and the
   cell beyond the chain is enterable. Move every accepted pushable one cell,
   extend the leading edge by the whole line, and repeat for `to_obstacle` mode.
4. If the first line is blocked, retain the leading `collapseThickness` slices
   and remove the trailing slices. The perpendicular extent does not change.
   If this changes no cells, follow `rejectNoOpMoves`.
5. After an accepted inflation or collapse, compare the complete block cell set
   with every unfinished target cell set. Exact equality permanently completes
   a target and increments `completedTargetsVariable`; containment is not a
   match.
6. A completed target is consumed only after the block footprint is disjoint
   from its full rectangle. Its markers are cleared, then `onLeave` optionally
   changes every target cell to impassable ground or an unpushable wall. A
   target never reactivates.

The target state is stored in ordinary variables, so it participates in solver
state identity and survives engine copies.

**Observation:** in named mode the system publishes a status block
([observation hooks](#observation-hooks)): the header
`Target status (exact <object> footprint match required):`, then one line per
target with its authored cells (from the level's `board`, so a consumed target
keeps its geometry) and `unfinished (<covered>/<total> cells covered)`,
`completed, still occupied by <object>`, or `completed and converted to ...
after full vacancy`. Names follow the
[shared observation symbol](02_game.md#shared-observation-symbols) rule. Packs that only need deformation can
leave `targets` empty and use another goal system.

---

### 2.21 `beam`

**Purpose:** Let the player tap-select a source entity, aim it with a
directional action, and — every turn, unconditionally, like `sonar` — trace a
ray from each aimed source across the board: straight through empty cells,
bent at cells whose kind is a key in `reflectors` (via a plain
incoming-direction → outgoing-direction map, so any reflector shape a game
defines needs only its own map entry), stopped by a blocking-tagged cell or
the board edge, and stopped — with the configured hit variable set — at a
target-tagged cell. A `splitters`-configured cell forks the single incoming
beam into several independent outgoing ones instead of bending it into one,
so a single emitter can reach more than one target through a single divider
— but only from the directions that cell's config actually maps; every other
approach is simply blocked, since the piece occupies its whole cell. A beam
segment that steps into a cell some other segment already touched this turn
— crossing another source's beam, a sibling split branch, or its own path
looped back — also stops there, with `intersectionVariable` set, so a "no
overlapping beams" constraint is just another opt-in stop condition. A
reflector cell is the one exception: `reflectors` folds its four incoming
directions into exactly two straight-line channels through the cell (e.g. a
backslash's up↔right and down↔left), each running through a different,
non-overlapping half of the cell, so a second visit through the *other*
channel this turn isn't a real overlap — it's allowed, reflects normally, and
paints `reflectorDualGlowKinds` instead of the usual per-direction glow to
show both channels lit at once. This is the generic hook for any line-based
mechanic that bends off configurable cell kinds: light/mirror puzzles, wires,
sound or sight that ricochets — or splits.

**Phase:** `action_resolution` for selection and firing (they consume player
input); `npc_resolution` for the trace itself — it recomputes every turn from
whatever the board currently looks like, independent of which action fired,
so placing (or, via another system, removing) a reflector updates the visible
beam immediately without a separate "re-fire" step.

**Events emitted:** `actor_selected` (a source was selected — reuses
`individual_actors`' event name so selection-only turns aren't charged against
`max_actions`, matching that system's rationale), `beam_aimed` (a source's
facing changed), `beam_traced` (once per branch per turn — position is always
the source's, so a `splitters`-forked source emits more than one of these in
the same turn, each with its own full path and whether it reached a target),
`beam_cell_revealed`
(once per marker painted this turn, in trace order — position, `pathLayer`,
and the marker kind chosen for it; purely a renderer hook so a UI can play the
path back cell-by-cell instead of the board simply appearing fully painted,
since the state write itself already happened all at once).
Both are conditional on something actually changing: the board write for a
traced cell happens every turn regardless (the state must stay correct even
when nothing follows from it), but `beam_cell_revealed` for that cell — and
`beam_traced` for its whole branch — fires only when the painted kind differs
from what the cell already showed entering this turn. Since the retrace
itself reruns every turn unconditionally, a source whose trace hasn't
actually changed (nothing moved, nothing was placed on its path) would
otherwise re-report an identical result every single turn, including ones
where the only actual input was an unrelated `selectAction` tap — which
matters because that pairs with the `actor_selected` exemption above: a
selection-only turn must produce *no* events besides `actor_selected` to
actually read as free, so `beam`'s own per-turn bookkeeping cannot leak
through as if it were a real consequence of the action.

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `selectAction` | string | `"tap_cell"` | Action id used to select a cell. Must carry a `position` param. |
| `fireAction` | string | — | Optional. A single parameterized action id that aims the currently selected source, carrying a `direction` param restricted to the four cardinals — e.g. a keyboard/gamepad binding. |
| `fireActions` | object | `{"fire_up":"up","fire_down":"down","fire_left":"left","fire_right":"right"}` | Zero-param action id → fixed direction. Needed because most control-button UIs (including the reference Flutter app) only render zero-param actions, so a single parameterized `fire` action has no button to press. Both `fireAction` and `fireActions` are checked; a game may offer either or both. |
| `sourceLayer` | string | `"objects"` | Layer holding source entities. |
| `sourceTags` | array of strings | `["beam_source"]` | Tag(s) identifying source entity kinds. |
| `facingParam` | string | `"facing"` | Instance param on a source entity holding its current aim direction (`"up"`/`"down"`/`"left"`/`"right"`), or absent/non-string when unaimed. |
| `selectedCellVariable` | string | `"selectedCell"` | Runtime variable set to `[x,y]` on every successful `selectAction`, regardless of what was tapped. Lets another system (e.g. `terrain_edit`'s `positionVariable`) target the same tap. |
| `selectedSourceVariable` | string | `"selectedSource"` | Runtime variable set to `[x,y]` only when the tapped cell held a source; unaffected by taps on other cells, so it keeps its last value ("what am I aiming right now") independent of placement taps in between. |
| `blockingLayers` | array of strings | `["ground"]` | Layers scanned at each traced cell, in order; the trace uses the first matching outcome (target, then reflector, then blocker) across all of them. |
| `blockingTags` | array of strings | `["solid"]` | Tags that stop the beam outright at a cell (no redirect). |
| `targetTags` | array of strings | `["goal_target"]` | Tags that end the trace with a hit. |
| `hazardTags` | array of strings | `[]` | Tags that end the trace at a cell without a hit, setting `hazardVariable` instead. Checked before `reflectors`/`blockingTags`, so a hazard-tagged cell always stops the beam even if it would otherwise also reflect or block. Empty by default — the mechanic is off unless a game opts in. |
| `reflectors` | object | `{}` | Map of entity kind → `{"up": dir, "down": dir, "left": dir, "right": dir}`, giving the outgoing direction for each incoming direction. A kind absent from the map is not a reflector. |
| `splitters` | object | `{}` | Map of entity kind → `{incoming direction: [outgoing direction, ...]}`. Checked before `reflectors` (a kind can be one or the other, not both), so a splitter-kind cell forks the single incoming beam into one independent branch per listed direction instead of bending it into one — a single emitter can then reach more than one target through a single divider. A splitter kind occupies its whole cell physically, unlike a reflector: an incoming direction absent from a kind's map is **not** a pass-through — it's the solid, unsplit side of the piece, so that approach is simply blocked (no redirect, no continuation), the same terminal outcome as `blockingTags`. Only a direction explicitly listed divides the beam. |
| `hitVariable` | string | — | Runtime variable set to `1` when any aimed source's trace reached a target this turn, else `0`. Pair with a `variable_threshold` goal. Stays meaningful with `splitters` in play, but stops distinguishing outcomes once a level has more than one target — see `allTargetsHitVariable`. |
| `hazardVariable` | string | — | Runtime variable set to `1` when any aimed source's trace touched a `hazardTags` cell this turn, else `0`. The system only sets the variable — pairing it with a level's `variable_threshold` `loseCondition` is what actually ends the level, the same generic mechanism `max_actions` and other lose conditions already use. |
| `intersectionVariable` | string | — | Runtime variable set to `1` when any beam segment traced this turn — any source, any branch — steps into a cell some *other* (or the same, looped-back) segment already stepped into this turn, else `0`. Checked before every other role at each new cell, so a crossing ends that branch immediately regardless of what's actually there (a plain floor cell, a reflector, even a target) — except a `reflectors`-kind cell revisited through its *other* diagonal channel (see `reflectorDualGlowKinds`), which isn't a real overlap and doesn't count. Pair with a `variable_threshold` `loseCondition` for a "beams may never overlap" constraint. |
| `pathLengthVariable` | string | — | Runtime variable set every turn to the summed length, in cells, of every currently-hitting source's path (each source's own cell excluded, its target cell included); `0` when nothing hits. Summed rather than per-source so it stays meaningful once a level has more than one source — it reads as "total beam material spent," reducing to plain path length for a single source. Pair with an `lte` `variable_threshold` goal to set a maximum-length budget: with several otherwise-valid routes to a target, only those at or under the budget win, so a level can force the shorter of two routes without banning the longer one outright. |
| `allReflectorsUsedVariable` | string | — | Runtime variable set every turn to `1` when every reflector-kind **or** splitter-kind entity currently on `blockingLayers` lies on some source's traced path, `0` if at least one doesn't. This is about *placement*, not budget — a `budgetVariable` (on the `terrain_edit` system placing reflectors) reaching zero only proves every reflector was placed *somewhere*; a player can satisfy that by dropping leftovers on cells the beam never reaches. Checking placement against the trace is what actually forces a route using every reflector. Pair with a `gte 1` `variable_threshold` goal — and, if a level also requires every reflector to have been placed at all (not just that whichever ones exist are on-path), add separate `lte 0` `variable_threshold` goals on each `budgetVariable` too. |
| `allTargetsHitVariable` | string | — | Runtime variable set every turn to `1` when every target-tagged entity currently on `blockingLayers` was reached by some branch of some source's trace this turn, `0` if at least one wasn't. The multi-target counterpart to `allReflectorsUsedVariable`'s placement check — exists because `hitVariable` alone can't distinguish "reached one of several targets" from "reached all of them," which matters once `splitters` lets a single emitter aim at more than one. Pair with a `gte 1` `variable_threshold` goal. |
| `pathLayer` | string | `"markers"` | Layer written with visual-only trace markers. |
| `pathKind` | string | — | Entity kind painted along each traced path, cleared and repainted every turn. Omit to skip path visualisation entirely (no board writes). Acts as the fallback for any traced cell not matched by a more specific kind below. |
| `segmentKindHorizontal` / `segmentKindVertical` | string | — | Marker kind for a plain traversed cell (no reflector, blocker, or target there), chosen by the axis of the direction the beam was moving through it. Lets a game show a horizontal vs. vertical beam sprite instead of one uniform `pathKind`. |
| `reflectorGlowKinds` | object | `{}` | Map of reflector entity kind → `{incoming direction: marker kind}`, keyed by the direction the beam was moving when it *entered* that cell (before this cell's own reflection). A reflector kind bends the same visible pair of cell edges for two of the four incoming directions (e.g. a backslash bends the same edges for `up` and `right`, and again — a different pair — for `down` and `left`), so a game typically only needs two distinct marker kinds per reflector kind, repeated across their matching incoming directions. |
| `reflectorDualGlowKinds` | object | `{}` | Map of reflector entity kind → marker kind, no direction key — used instead of `reflectorGlowKinds` for a cell reached a second time this turn through its other diagonal channel (see the note on `intersectionVariable` above), since at that point both channels are lit and there's no single "incoming direction" left to key by. Unset, such a cell falls back to `reflectorGlowKinds` for whichever direction the second visit used, same as any other reflector hit. |
| `splitterGlowKinds` | object | `{}` | Same shape as `reflectorGlowKinds`, for `splitters` entity kinds. Unmatched, a splitter cell falls back to `pathKind` like any other traversed cell. |
| `blockedKinds` | object | `{}` | Map of incoming direction → marker kind for the cell that stopped the beam, keyed the same way as `reflectorGlowKinds` — lets a wall/blocker show which of its faces is being hit. Does not apply to a `splitters`-kind cell blocked on its unmapped side — see `splitterBlockedKinds`. |
| `splitterBlockedKinds` | object | `{}` | Map of splitter entity kind → `{incoming direction: marker kind}`, for a `splitters`-kind cell entered from a direction absent from its own map. Kept separate from `blockedKinds` because the two are visually distinct: `blockedKinds` is the beam crashing into an obstacle, while this is the splitter's own solid, unmapped side — not damage, just the piece as it always looks. Unlike every other marker field, an unmatched cell here does **not** fall back to `blockedKinds` or `pathKind` — no override configured means no marker at all, leaving the piece's own sprite undecorated. |
| `hitTargetKind` | string | — | Marker kind for the cell that completed a hit, overriding `pathKind` there specifically (e.g. an "energized" target sprite distinct from the plain beam-path marker). |
| `hazardKind` | string | — | Marker kind for the cell that stopped the beam at a `hazardTags` hazard. Unlike every other role, a hazard cell does *not* fall back to `pathKind` when this is unset — its own entity sprite is left exactly as-is, since the level typically ends the instant the beam reaches it and there's no time for a beam-path marker to matter. Set it only if a game wants an explicit effect (e.g. an explosion sprite) instead. |
| `intersectionKind` | string | — | Marker kind for the cell where a beam crossed an existing beam segment. Same non-fallback exception as `hazardKind`, for the same reason: the run ends there. |
| `splitterIntersectionKinds` | object | `{}` | Map of splitter entity kind → marker kind, for an `intersection` landing on a `splitters`-kind cell — e.g. a beam re-entering a divider it (or another branch) already used. Kept separate from `intersectionKind` because the two read very differently: a plain crossing is two beam lines meeting, while this is a specific piece being re-entered. Falls back to `intersectionKind` when unset for that entity kind, unlike `splitterBlockedKinds`'s stricter no-fallback rule. |
| `intersectionGlowKind` | string | — | Marker kind for a plain `'segment'` cell whose *position* some other branch later collided into — i.e. the cell as the original, unsuspecting branch left it, not the collision cell itself (that's `intersectionKind`/`splitterIntersectionKinds`). Lets a game show both ends of a crossing: this cell picks up a "beams cross here" glow (e.g. a plus shape) instead of its ordinary straight segment, and — since painting always happens after every branch has finished tracing — the actual collision cell still resolves to `intersectionKind`/`splitterIntersectionKinds` regardless of paint order. Unset, the original cell keeps its normal segment marker as if nothing had crossed it. |
| `maxSteps` | integer | `200` | Safety cap on trace length, so a loop between two facing reflectors terminates instead of hanging. |

Example config:
```json
{
  "sourceTags": ["beam_source"],
  "reflectors": {
    "mirror_backslash": {"up": "left", "down": "right", "left": "up", "right": "down"},
    "mirror_forward_slash": {"up": "right", "down": "left", "left": "down", "right": "up"}
  },
  "hitVariable": "beamHitTarget",
  "pathKind": "beam_path"
}
```

**Behavior:**
1. On `selectAction`, record the tapped cell in `selectedCellVariable`
   unconditionally. If it holds a `sourceTags`-matching entity, also record it
   in `selectedSourceVariable` and emit `actor_selected`.
2. On `fireAction` (direction read from its param) or any action id listed as
   a key in `fireActions` (direction taken from that entry's value), if
   `selectedSourceVariable` names an in-bounds cell still holding a source
   entity, write the resolved direction into that entity's `facingParam` and
   emit `beam_aimed`. Otherwise no-op.
3. Every turn, for every entity on `sourceLayer` tagged `sourceTags` whose
   `facingParam` holds a cardinal direction: step cell by cell from the source
   in that direction. At each new cell, first check whether some beam segment
   traced earlier this turn — this source's own path looping back, an earlier
   sibling of a split, or a different source's beam entirely — already
   stepped into it. If that cell holds a `reflectors`-kind entity, a repeat
   visit is allowed once through the *other* of its two diagonal channels
   (the channel not yet used there this turn) — it isn't a real overlap, so
   it reflects normally and is flagged to paint `reflectorDualGlowKinds`
   instead of the ordinary per-direction glow; a second visit through the
   *same* channel, or any revisit of a non-reflector cell, ends the branch
   there without a hit and sets `intersectionVariable`, regardless of what's
   actually at that cell (this check runs before target/hazard/splitter/
   reflector/blocker, taking priority over all of them). Otherwise, check
   `blockingLayers` in order; the
   first entity found there that matches `targetTags` ends that branch as a
   hit, the first that matches `hazardTags` ends it without a hit (checked
   before splitters, reflectors, and blockers, so a hazard-tagged cell always
   stops the beam), the first that matches a key in `splitters` either forks
   the trace — if the incoming direction has a mapped output list, stepping
   independently from that cell in each of those directions, each continuing
   as its own branch subject to all the same rules from here on — or, if the
   incoming direction has no entry in that kind's map, ends the branch without
   a hit exactly like a `blockingTags` cell (a splitter kind occupies its
   whole cell physically; an unmapped approach is the solid, unsplit side of
   the piece, not a pass-through), the first that matches a key in
   `reflectors` changes the current direction to that kind's mapped outgoing
   direction for the incoming direction and continues, and the first that
   matches `blockingTags` ends the branch without a hit. An empty cell (or a
   cell whose entity matches none of the five) is simply traversed. A branch
   also ends at the board edge or after `maxSteps`. A source whose path never
   crosses a `splitters` cell produces exactly one branch, so nothing here
   changes for a game that never configures `splitters`; a source whose path
   never crosses itself or another source's produces no `intersection` cell,
   so nothing here changes for a game that never configures
   `intersectionVariable`.
4. Every source is fully traced before any painting happens — painting a
   cell needs to know the complete set of positions where a collision
   happened *anywhere* this turn, including collisions from sources or
   branches traced after it, so `intersectionGlowKind` (step-3 cells that
   turn out to have been crossed) can't be resolved mid-trace. Before
   retracing, clear every entity on `pathLayer` whose kind is any of
   `pathKind`/`segmentKindHorizontal`/`segmentKindVertical`/`hitTargetKind`/`hazardKind`/`intersectionKind`/`intersectionGlowKind`,
   or a value anywhere in `reflectorGlowKinds`/`reflectorDualGlowKinds`/`splitterGlowKinds`/`splitterBlockedKinds`/`splitterIntersectionKinds`/`blockedKinds`
   — i.e. every kind this turn's trace could possibly paint. Then, for each
   cell any branch traversed this turn (not the source's own cell), paint the
   first of: a `reflectorDualGlowKinds` match (reflector cells reached
   through both channels this turn only), a
   `reflectorGlowKinds`/`splitterGlowKinds`/`hitTargetKind` match for that
   cell's role and incoming direction, an `intersectionGlowKind` match for a
   plain cell whose position some other branch later collided into, a
   `segmentKindHorizontal`/`segmentKindVertical` match for a plain cell, or
   `pathKind` — whichever is configured first in that order and non-null,
   else no marker at all for that cell. A `splitters`-kind cell blocked on
   its unmapped side is its own case: it resolves only to
   `splitterBlockedKinds` for that entity kind and direction (usually
   unset) and never falls back to `blockedKinds` or `pathKind`, so its own
   sprite stays undecorated by default — visually distinct from a wall
   actually stopping the beam, which still uses `blockedKinds`. The hazard
   and intersection roles are the same kind of exception: each resolves
   only to its own `hazardKind`/`intersectionKind` (usually unset) and
   never falls back to `pathKind`, so that cell's own entity sprite (or,
   for an intersection on a plain floor cell, nothing) stays undecorated by
   default. An intersection on a `splitters`-kind cell checks
   `splitterIntersectionKinds` for that entity kind first — unlike
   `splitterBlockedKinds`, an unmatched entry here still falls back to the
   ordinary `intersectionKind`, since a game that hasn't opted a specific
   divider shape into its own collision art should still see the generic
   one rather than nothing.
5. Set `hitVariable` to `1` if any branch of any source's trace ended in a hit
   this turn, else `0`. Set `hazardVariable` to `1` if any branch touched a
   `hazardTags` cell this turn, else `0`. Set `intersectionVariable` to `1` if
   any branch crossed an already-traced beam segment this turn, else `0`. Set
   `pathLengthVariable` to the sum of every hitting branch's path length this
   turn, else `0`. Set `allReflectorsUsedVariable` to `1` if every
   reflector-kind or splitter-kind entity on `blockingLayers` this turn lies
   on some branch's traced path (any source, any branch, hit or not), else
   `0`. Set `allTargetsHitVariable` to `1` if every target-tagged entity on
   `blockingLayers` this turn was reached by some branch (any source), else
   `0`.

**Reuse:** Game-agnostic — any line-based mechanic that bends off configurable
cell kinds: light/mirror puzzles, wires, sound or sight that ricochets off
walls.
### 2.22 `cell_rotation`

**Purpose:** Replace one entity with the next kind in a configured cycle when
the player selects its cell. This is a generic primitive for roads, mirrors,
arrows, valves, and similar orientation states.

**Phase:** `action_resolution`

**Events emitted:** `cell_transformed`, `action_vetoed`

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `rotateAction` | string | `"rotate_cell"` | Action id that carries a `position` parameter. |
| `layer` | string | `"ground"` | Layer containing the rotatable entity. |
| `cycles` | object | `{}` | Current kind → next kind map. Closed cycles are authored by mapping the final orientation back to the first. |
| `blockingLayers` | array of strings | `["objects"]` | Layers checked before rotation. |
| `blockingTags` | array of strings | `[]` | A blocker vetoes rotation when it has any listed tag. An empty list makes every entity on a blocking layer block. |

An invalid position, a kind absent from `cycles`, an unknown next kind, or a
blocked cell vetoes the entire action. A vetoed rotation does not advance the
turn or trigger later systems.

```json
{
  "id": "rotate_roads",
  "type": "cell_rotation",
  "config": {
    "cycles": {
      "road_h": "road_v",
      "road_v": "road_h",
      "corner_ne": "corner_se",
      "corner_se": "corner_sw",
      "corner_sw": "corner_nw",
      "corner_nw": "corner_ne"
    }
  }
}
```

### 2.23 `routed_motion`

**Purpose:** Advance tagged entities along deterministic route tiles after each
accepted player action. Movement can be one cell per turn or continue along the
connected route until the mover reaches a break, exit, or closed cycle.

**Phase:** `npc_resolution`

**Events emitted:** `tile_moved`, `entity_path_moved`, `object_removed`,
`routed_motion_blocked`, `routed_motion_failed`, `variable_changed`

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `moverLayer` | string | `"objects"` | Layer holding routed movers. |
| `moverTag` | string | `"routed_mover"` | Tag selecting movers. |
| `routeLayer` | string | `"ground"` | Layer holding route tiles. |
| `routeSelectorLayer` | string | unset | Optional layer whose entity kind selects one branch of a nested route entry on the destination cell. Missing or unmapped selectors leave that approach disconnected. |
| `headingParam` | string | `"heading"` | Mover parameter containing its next cardinal direction. |
| `matchParam` | string | unset | Optional mover parameter matched against an exit. When unset, every tagged exit matches. |
| `exitLayer` | string | `"markers"` | Layer holding exits. |
| `exitTag` | string | `"route_exit"` | Tag identifying exit entities. |
| `exitMatchParam` | string | value of `matchParam` | Exit parameter matched against the mover. |
| `exitRequiresRoute` | boolean | `true` | Whether the destination cell's route must accept the mover's incoming side. Set `false` when a matching exit itself accepts arrival from any direction. |
| `gateLayer` | string | unset | Optional layer holding local route gates. When unset, gate checks are disabled. |
| `gateClosedTag` | string | `"route_closed"` | Tag identifying a gate state that blocks movement. |
| `gateEntrySideParam` | string | `"entrySide"` | Gate parameter naming the one incoming side it controls. Missing or `"any"` blocks every approach. |
| `failureVariable` | string | `"routedMotionFailures"` | Counter incremented once when a route tick fails. |
| `movementMode` | string | `"single_step"` | `"single_step"` advances one cell; `"until_blocked"` repeatedly advances through connected route cells in the same turn. |
| `blockedBehavior` | string | `"fail"` | In `until_blocked` mode, `"stop"` leaves blocked movers safely in place and emits `routed_motion_blocked`; `"fail"` retains failure-counter behavior. |
| `allowUTurns` | boolean | `true` | Whether a route may send a mover directly back toward the cell it just left. Applies to both movement modes. |
| `maxTravelSteps` | integer | board area × 4 × mover count | Positive safety bound for continuous microsteps. Repeated route state normally terminates first. |
| `routes` | object | `{}` | Route kind → incoming side → outgoing direction, or route kind → incoming side → selector kind → outgoing direction when `routeSelectorLayer` is set. Each bidirectional path declares both directions. |

In `single_step` mode, all movers read one board snapshot and commit together.
A tick fails atomically if a mover leaves the board, lacks a valid source or
destination connection, enters a non-mover, reaches a non-matching exit, swaps
head-on, shares a destination, or is blocked by a mover that cannot leave. No
mover changes cells on a failed tick. A convoy may enter cells vacated by its
leading movers in the same successful tick.

When `gateLayer` is configured, a closed gate on the destination cell blocks
only movers entering from its configured side. The incoming side is the
opposite of the mover's heading: a mover heading right enters from `left`.
This allows one signal to control one junction approach without stopping
unrelated routes or approaches.

When `routeSelectorLayer` is configured, an incoming-side route may be an
object keyed by the selector entity kind on that destination cell. This models
a local switch or signal-controlled junction without coupling unrelated cells.
If the selector is missing, or its kind has no configured branch, the mover
waits or fails according to `blockedBehavior`. Plain string routes remain
unchanged and may be mixed with selected routes in the same route map.

In `until_blocked` mode the same simultaneous collision checks run for each
internal microstep. Movers with `blockedBehavior: "stop"` become inactive for
the rest of that player turn when they meet a break, boundary, disallowed
U-turn, wrong exit, or occupied destination; unrelated movers may continue.
Their travelled cells are emitted as one ordered `entity_path_moved` event so
renderers can animate corners faithfully. If the complete routed state repeats,
the system has traversed a closed cycle: it emits `routed_motion_blocked` with
reason `route_cycle` and ends the resolution instead of looping forever.

When a mover reaches a matching exit it is removed instead of being stored at
the destination and emits `object_removed`. Single-step movement also emits
`tile_moved`; continuous movement records the final cell in
`entity_path_moved`. This allows an `all_cleared` goal on the mover tag.

```json
{
  "id": "traffic",
  "type": "routed_motion",
  "config": {
    "movementMode": "until_blocked",
    "blockedBehavior": "stop",
    "allowUTurns": false,
    "matchParam": "channel",
    "exitMatchParam": "channel",
    "routeSelectorLayer": "markers",
    "routes": {
      "road_h": {"left": "right", "right": "left"},
      "corner_nw": {"left": "up", "up": "left"},
      "signal_junction": {
        "left": {
          "signal_right_green": "right",
          "signal_up_green": "up"
        }
      }
    }
  }
}
```

---

### 2.24 `turn_cycle`

**Purpose:** Advance selected entity kinds through a deterministic cycle during
accepted turns. A common use is a signal clock whose two internal yellow phases
share the same visual but lead to different next states.

**Phases:** `action_resolution` (records whether the action triggers the
clock), then `npc_resolution` (applies the cycle)

**Events emitted:** `cell_transformed`

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `triggerActions` | string[] | `[]` | Actions that advance the cycle. Empty means every accepted action. |
| `layer` | string | `"markers"` | Layer containing entities to cycle. |
| `cycles` | object | `{}` | Current kind → next kind. Kinds absent from this map remain unchanged. Entity parameters are preserved. |

NPC systems run in declaration order. Put `turn_cycle` before a system that
should observe the new kind, or after a system that should observe the old
kind. For example, a traffic game can place the signal clock before
`routed_motion` so the light changes first and vehicles respond to the colour
currently shown during movement. A vetoed action never reaches NPC resolution,
so it does not advance the cycle. Undo restores the prior kind together with
the rest of the board state.

```json
{
  "id": "signal_clock",
  "type": "turn_cycle",
  "config": {
    "triggerActions": ["rotate_cell"],
    "layer": "markers",
    "cycles": {
      "signal_red": "signal_yellow_to_green",
      "signal_yellow_to_green": "signal_green",
      "signal_green": "signal_yellow_to_red",
      "signal_yellow_to_red": "signal_red"
    }
  }
}
```

---

### 2.25 `balance_regions`

**Purpose:** Terrain driven by where bodies stand. The floor is divided into two
**pans**; every body standing on a pan contributes its weight, the heavier pan is
*down*, and equal weight is *level*. That **attitude** is written to a state
variable, and cells marked as **leaves** become solid floor or open shaft
depending on it. No player action is involved: the verb is where the bodies are.

This is the generic hook for see-saw halls, pressure-balanced bridges, sinking
rafts and tug-of-war boards — any game where the shape of the board is a
function of its occupants rather than of a switch.

**Phase:** `npc_resolution` — declare this system **after** any
[`follower_npcs`](#214-follower_npcs) system, so the attitude reflects both the
avatar's move and the NPCs'. Systems run in declaration order within a phase.
The system additionally runs once at **level load**, so an authored board cannot
contradict its own opening attitude for a turn.

**Events emitted:** `cell_transformed` for each leaf that changes state, and
[`entity_fell`](05_rules.md#entity_fell) for each body dropped by a leaf opening
beneath it.

**Config:** a `groups` object, each value a balance group:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `pans` | array | — | **Required, exactly two.** Each `{"name": string, "groundTags": [string]}`. A cell belongs to a pan when its ground kind carries one of that pan's tags; a cell in neither pan is neutral and weighs nothing. |
| `weights` | object | `{}` | Entity kind → integer weight. Kinds absent from the map weigh nothing; non-integer values are ignored. |
| `avatarWeight` | integer | `1` | The avatar's contribution while it stands on a pan. |
| `weightLayers` | array | `["actors"]` | Layers searched for weighted bodies. Also the layers a falling leaf empties. |
| `groundLayer` | string | `"ground"` | Layer holding pan floors and leaves. |
| `stateVariable` | string | — | Receives the attitude: `-1` first pan down, `0` level, `+1` second pan down. Omit it and the attitude stays internal. |
| `totalsVariables` | object | — | Pan name → variable receiving that pan's current total weight (an unnamed pan is `"first"` / `"second"`). Written with the attitude on every settle pass, so the totals always describe the same board as the attitude — derived state, adding nothing to the state key. Entries naming no pan or no variable are ignored; omit the field and nothing is written. |
| `markerLayer` | string | `"objects"` | Layer holding leaf markers. |
| `leaves` | array | `[]` | Each `{"marker": kind, "solidWhen": [pan name or "level"], "solidKind": kind, "openKind": kind}`. `openKind` defaults to `"void"`. |
| `fallVariable` | string | `"fell"` | Incremented when the avatar is dropped, so a `variable_threshold` lose condition ends the level the same turn. |

```json
{
  "id": "balance",
  "type": "balance_regions",
  "config": {
    "groups": {
      "hall": {
        "pans": [
          {"name": "west", "groundTags": ["pan_west"]},
          {"name": "east", "groundTags": ["pan_east"]}
        ],
        "weights": {"ram": 1, "carriage": 1},
        "avatarWeight": 1,
        "stateVariable": "attitude",
        "markerLayer": "objects",
        "fallVariable": "fell",
        "leaves": [
          {"marker": "hinge_west", "solidWhen": ["west"], "solidKind": "leaf_plate", "openKind": "void"},
          {"marker": "hinge_level", "solidWhen": ["level"], "solidKind": "leaf_plate", "openKind": "void"}
        ]
      }
    }
  }
}
```

**Resolution order**, per group, per settle:

1. Sum the weights of every `weightLayers` body standing on each pan, plus
   `avatarWeight` if the avatar is on one.
2. Compare the totals; write the attitude to `stateVariable` and each total to
   its `totalsVariables` entry.
3. For each marker on `markerLayer` naming a leaf spec, set the ground beneath
   it to `solidKind` when the attitude is one of `solidWhen`, else `openKind`.
4. For each leaf that just opened, remove any `weightLayers` body standing on it
   and emit `entity_fell`; if the avatar is standing there, increment
   `fallVariable` instead — it stays on the board so the renderer can draw the
   fall, and the lose condition ends the level in the same turn.
5. Repeat from 1 if anything changed. A repeat can only happen because a body
   fell, and a fall strictly removes weight, so this terminates; a hard cap of
   four passes guards against a malformed level.

**Why leaves are found through markers.** An open leaf must be `void`: that is
the only ground kind NPC movement refuses, and NPCs do not read ground tags. But
once a leaf is `void` it is indistinguishable from every wall on the board, so
scanning the ground for leaf kinds could never find it again. The marker is what
remembers where a leaf lives — and it doubles as the only thing that tells the
player where a closed leaf is and which attitude opens it.

**Tolerance contract** (both engines must agree, so it is stated rather than
implied): a missing or non-object `groups` makes the system **inert**. A group
whose `pans` is not a list of exactly two entries is skipped. Weights that are
not integers are ignored, as is a marker naming no leaf spec. Ground under a
marker that is neither `solidKind` nor `openKind` is **left untouched** — the
level meant it. Objects on a falling leaf do not fall; only `weightLayers`
bodies and the avatar do.

**Reuse:** Game-agnostic. Any pack can define pans over its own floor kinds and
weight whatever entities it likes; nothing here knows about a particular game.

---

### `cascade_cells`

**Purpose:** Add charge to one tapped cell, then resolve a deterministic series
of synchronous threshold waves. Every cell carries its mutable charge, trigger
threshold, and propagation-kernel name as entity parameters. Kernels are
configured lists of local `[dx,dy]` offsets, so the same system supports
orthogonal, diagonal, horizontal, vertical, and future finite neighbourhoods
without game-specific branches.

**Phase:** `action_resolution`. The click and every wave resolve atomically in
one system call. The system deliberately does not spend one outer rules-engine
cascade pass per wave: gameplay depth must not depend on `maxCascadeDepth`, and
an over-limit transition must be able to emit `action_vetoed` and roll back the
whole turn rather than accept a partially settled board.

**Events emitted:** `cell_charged` for the click and each aggregated incoming
update, `cascade_wave_started`, `cell_exploded`, optional
`cascade_kernel_switched`, `cascade_wave_completed`, and `cascade_settled`. Same-wave positions are sorted
row-major only for deterministic logs; that order has no gameplay meaning.
`cell_charged` includes the row-major `sourcePositions` that contributed to an
aggregated cascade update. Charge and explosion events include `param` when a
non-default `chargeParam` is configured, allowing renderers to replay the
transition without assuming that the mutable field is named `charge`.

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `action` | string | `"tap_cell"` | Position-carrying action that charges a cell. |
| `cellLayer` | string | `"objects"` | Layer containing cascade cells. |
| `cellTag` | string | `"cascade_cell"` | Tag identifying legal cells and propagation destinations. |
| `chargeParam` | string | `"charge"` | Mutable non-negative integer entity parameter. |
| `thresholdParam` | string | `"threshold"` | Positive integer entity parameter. |
| `kernelParam` | string | `"kernel"` | String entity parameter naming one configured kernel. |
| `clickDelta` | integer | `1` | Positive charge added by a legal click. |
| `kernels` | object | PLUS/X/H/V map below | Kernel name to a finite list of integer `[dx,dy]` offsets. |
| `kernelSwitch` | object or absent | absent | Enable one-use kernel changes. Optional `targetParam`, `nextKernelParam`, and `usedParam` names default to `switchTarget`, `switchKernel`, and `switchUsed`. |
| `maxWaves` | integer | `1000` | Defensive positive wave limit. Reaching it vetoes and rolls back the action. |

Default kernels:

```json
{
  "plus": [[0,-1], [1,0], [0,1], [-1,0]],
  "x": [[-1,-1], [1,-1], [1,1], [-1,1]],
  "h": [[-1,0], [1,0]],
  "v": [[0,-1], [0,1]]
}
```

**Wave algorithm:** after the click, take one snapshot and collect every cell
with `charge >= threshold`. Each collected cell explodes once: subtract its
threshold and emit `+1` through every configured offset. Sum all incoming
charges by destination, then commit all subtractions and additions together.
If `kernelSwitch` is enabled, an exploding unused source with a target position
and next-kernel parameter changes that target's kernel and marks itself used
after the charge commit. A target exploding in the same wave still emits from
its pre-wave kernel; the new kernel applies from the following wave. Multiple
same-wave switches to one target must agree on its new kernel or the complete
action is vetoed. An empty configured kernel is valid and emits nothing.
Cells made unstable by this commit wait until the next wave. A cell that remains
unstable after subtraction may explode again in that next wave. Propagation to
an out-of-bounds or non-`cellTag` destination dissipates.

Malformed participating cells (negative/non-integer charge, non-positive or
non-integer threshold, or an unknown kernel), malformed configuration, an
invalid click target, and a wave-limit hit all veto the action transactionally.

**Goal pairing:** use `board_match` with `matchParams: ["charge"]` for an exact
stable charge target. Thresholds remain static; with switches enabled, current
kernels and used flags are mutable transition state even when the goal does
not compare them.

**Reuse:** Any finite, deterministic threshold-propagation puzzle: energy
networks, pressure release, population toppling, signal avalanches, or local
automata driven by a single-cell input.

---

### `proximity_effects`

**Purpose:** Apply one or more configured effects when the avatar *successfully
enters* a cell orthogonally adjacent to an entity. It is a general arrival
reaction, not a path or line-of-sight test. The system consumes
`avatar_entered` in `cascade_resolution` and emits `proximity_triggered` for
each matching entity and reaction.

```json
{
  "id": "nearby",
  "type": "proximity_effects",
  "config": {
    "layer": "objects",
    "reactions": [
      {"tag": "gauge", "effect": "cycle", "param": "count", "modulus": 3},
      {"tag": "bomb", "effect": "threshold", "param": "count",
       "thresholdParam": "threshold", "triggerVariable": "dead"},
      {"tag": "hazard", "effect": "damage", "variable": "hp",
       "amount": 1, "triggerVariable": "dead"}
    ]
  }
}
```

| Field | Meaning |
|-------|---------|
| `layer` | Layer containing reactive entities; defaults to `objects`. |
| `reactions` | Ordered list of tag-matched reactions. Multiple adjacent entities all trigger on one arrival. |
| `tag` | Entity tag that selects a reaction. The entity's own cell may be solid; the avatar never enters it. |
| `effect: cycle` | Increment integer `param` (default `count`) modulo integer `modulus` (default 3, minimum 2). |
| `effect: threshold` | Increment integer `param`; when it reaches the entity's positive integer `thresholdParam` (default `threshold`), set `triggerVariable` to 1. The counter does not wrap. |
| `effect: damage` | Subtract positive integer `amount` (default 1) from integer state `variable`; set `triggerVariable` to 1 when the result is 0 or less. |

The destination is checked against the four cardinal neighbors in **up,
right, down, left** order. Each matching reaction fires once per arrival. A
move from one nearby cell to another nearby cell triggers again if the new
cell is adjacent. No reaction fires at level load, when leaving a nearby
cell, or on a blocked move. Reactions can overlap: each reads state left by
earlier reactions on that entity. Bad counter, threshold, damage, or modulus
values raise a configuration error instead of silently changing the puzzle.

`proximity_triggered` carries `position` (the entity), `avatarPosition`
(the destination), `kind`, `effect`, `value` (the resulting counter or
variable), and `delta` (negative damage amount; null for counter reactions).
The app can render a damage number over the avatar from that event. Counters
are entity params, so undo, state identity, and text
rendering see the same values as the engine. The system itself does not set
win/loss flags. Pair a fatal `triggerVariable` with a `variable_threshold`
lose condition **and** a safety goal (`dead == 0`) so death on the exit step
cannot win during goal evaluation.

Fragile ground needs no new system: a rule on `avatar_exited`, filtered by a
ground tag, can transform the vacated cell to `void`. Pair it with
`avatar_navigation` and a marker-based `reach_target` goal for an exit.

---

### 2.26 `fill_spill`

**Phase:** `action_resolution` (gates) + `npc_resolution` (settle); also settles
once at level load.

Standing water with a fixed volume, settled over a height map. Water is never
created or destroyed. It runs downhill, fills the lowest hollow first and rises
evenly; when it reaches the lowest lip of its hollow it stops exactly there and
the rest pours over into the next hollow. Water trapped below a lip stays
trapped, and two pools that meet become one pool with one level. Suits
irrigation, locks and canals, flooding, cisterns, tide pools, or any puzzle
about a conserved quantity finding its own level.

**Model.** Every ground kind listed in `heights` is passable to water at that
integer height; any other ground kind, and any cell holding one of the
`barriers.kinds`, is a bank. A *pool* is a connected set of water cells on
`waterLayer`. Its volume is an integer number of *units* — one unit fills one
cell by one height step — stored as a `units` param on the pool's lowest cell
(ties broken in reading order: row, then column). Every other cell of the pool
carries no params. The pool's level is `(units + Σ heights) / cells`, kept as
an exact fraction by both engines, never a float. A cell is under water only
when the level stands strictly **above** its ground: water exactly at a cell's
height leaves it dry.

**Settle.** Every settle takes each pool's volume and re-pours it at the pool's
lowest cell, pools in reading order of those cells:

1. **Run downhill.** From the pour cell, step to the lowest neighbour whose
   surface (level if wet, height if dry) is strictly lower, until none is. A
   wet cell adds the water to that pool; a dry pit starts a new pool.
2. **Rise.** Find the lowest surface on the pool's rim (its orthogonal
   neighbours). If the volume cannot lift the pool to it, the pool settles
   below it — done.
3. **Merge** any rim pool whose level equals that lowest surface, and rise
   again.
4. Otherwise the lowest rim surface is a dry height *x*. Take every dry rim
   cell at height *x*, plus the flat plateau of height-*x* cells they lead to.
   If any of those cells touches a surface lower than *x*, that is a **lip**:
   the pool stops at exactly level *x* (keeping `x·cells − Σ heights` units)
   and the rest is poured, from step 1, at the lowest such lower cell (ties in
   reading order). Otherwise the pool takes in the plateau, merges any pool
   that stands level with it, and rises again.

Re-pouring leaves a settled board unchanged, so the system can run every turn;
it only moves water when something changed, such as a gate opening. Because a
pool is only ever divided at a lip, and lips are whole heights, every volume
stays a whole number.

**Gates** are cells the avatar works by walking into them. A `closed` gate is
listed in `barriers.kinds`, so it holds water like a bank; walking into it turns
it `open`, and the water on either side can then pass over the gate's sill,
which is simply the ground height under it. Walking into an `open` gate closes
it again, **but only while no water stands on it** — a board cannot be dropped
against running water, and this is what keeps volumes whole. Gates should be
tagged `solid` so the avatar never enters them, and the system must be declared
**before** `avatar_navigation`, so it reads the avatar's position before the
move resolves.

**Markers** swap between a `dry` and a `wet` kind as water arrives and leaves
their cell, emitting `cell_transformed` (for example a `basin` that must be
filled, as the goal `all_cleared: basin`). **Flood** counting increments a
variable once for the avatar and once per `flood.kinds` entity standing under
water after a settle, so an ordinary `variable_threshold` lose condition ends
the level; pair it with a `variable_threshold` goal of `eq 0` when a win on the
same turn must not count. A marker pair may also name an `over` kind and a
positive integer `maxDepth`, making it a **banded** marker: it is `dry` while
the water on its cell stands at depth ≤ 0 (or the cell is dry), `wet` while
0 < depth ≤ `maxDepth`, and `over` when deeper, and it recovers to `wet` or
`dry` as the water falls back (for example a `bed` that must be watered but not
drowned, `bed` / `bed_ok` / `bed_deep`).

**Seeps** (optional) are slow leaks: cells holding a `seeps.kinds` entity
block the flood like a bank, but after each **turn's** settle (never at load)
every seep, in reading order, moves up to `rate` units across itself. The
source is the highest pool beside it (ties in reading order), and only water
standing above the seep's sill, the ground height under it, can leave; the
target is the lowest surface beside it outside that pool (ties in reading
order), and it must be lower than the source's level. Only water connected to
the seep's inlet cells can leave. Drainage stops at the higher of the sill and
the lowest inlet's ground height; if an internal ridge becomes dry first,
disconnected hollows retain their water at that ridge height while the
connected part continues draining. The transferred units are poured at the
target cell, and the board is settled again.
A seep moves nothing when that would leave the target side higher than the
source side, so two nearly level pools never trade a unit back and forth.
Blocking the target cell (for example with a pushable barrier) turns the seep
to its next-lowest neighbour, or stops it. Every turn is a tick, including a
move that bumps into a wall, so a seep makes the board change on its own.

**Siphons** (optional) are pipes over a bank that, once started, keep drawing a
pool down below their own crest. A cell holding a `siphons.empty` or
`siphons.running` entity is a bank — water never stands on it — and its
**crest** is the ground height under it; siphon kinds should be tagged `solid`.
After every seep has acted on a **turn** (every turn, including bumps; never at
load), each siphon acts in reading order. Its source is the highest pool
beside it (ties in reading order), its target the lowest surface beside it
outside that pool (ties in reading order), which must be lower than the
source's level. An `empty` siphon **starts** — turns `running` — whenever the
source pool stands strictly above its crest, and draws on that same turn. A
`running` siphon draws up to `rate` units a turn from the source to the target,
but only down to its **intake floor**, the lowest ground among its neighbours
in that pool. Only the part of the pool joined to the siphon's mouths (its
neighbours) falls: when the falling surface reaches an inner height that
divides the pool, the parts cut off from the mouths stay standing at exactly
that height and the joined part goes on falling. The drawn units are poured at
the target and the board is settled again. If the full amount would leave the
outlet side higher than the intake side, the siphon steps down to the next
smaller amount, and so on. A siphon turns `empty` on the first turn it moves
nothing. Walking into a `running` siphon (with `gateAction`, before gates are
checked) **vents** it, turning it `empty`; the vent holds only once the pool is
at or below the crest — otherwise the siphon starts again in that same turn's
settle.

**Events emitted:** [`water_settled`](05_rules.md#water_settled) when a settle
changed the water layer, `cell_transformed` for gates, siphons and markers
(siphon changes are listed before marker changes).

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `heights` | object | — | **Required.** Ground kind → integer height. Kinds absent from the map are banks. |
| `groundLayer` | string | `"ground"` | Layer holding the height map. |
| `waterLayer` | string | `"water"` | Layer holding water entities. |
| `waterKinds` | array | `["water"]` | Water kinds by depth band: the first for depth up to 1, the next for depth up to 2, and so on; the last covers everything deeper. |
| `barriers` | object | — | `{"layer": string, "kinds": [kind]}` — entities that block water like a bank. |
| `gates` | array | `[]` | Each `{"layer": string, "closed": kind, "open": kind}`. |
| `gateAction` | string | `"move"` | The action whose direction names the gate cell. |
| `markers` | object | — | `{"layer": string, "pairs": [{"dry": kind, "wet": kind}]}`. |
| `markers.pairs[].over` / `.maxDepth` | string / int | — | Optional, together: the kind for water deeper than `maxDepth` (a positive integer), making the pair a banded marker (see **Markers**). |
| `flood` | object | — | `{"variable": string, "layer": string, "kinds": [kind], "avatar": bool}` (`avatar` defaults to `true`). |
| `seeps` | object | — | `{"layer": string, "kinds": [kind], "rate": int}`: slow leaks (see **Seeps**). `layer` defaults to `"objects"`, `rate` to `1`. |
| `siphons` | object | — | `{"layer": string, "empty": kind, "running": kind, "rate": int}`: pipes that draw a pool below their crest (see **Siphons**). `layer` defaults to `"objects"`, `rate` to `1`. |

```json
{
  "id": "water",
  "type": "fill_spill",
  "config": {
    "heights": {"ground_0": 0, "ground_1": 1, "ground_2": 2, "ground_3": 3},
    "waterLayer": "water",
    "waterKinds": ["water_1", "water_2", "water_3"],
    "barriers": {"layer": "objects", "kinds": ["gate_closed"]},
    "gates": [{"layer": "objects", "closed": "gate_closed", "open": "gate_open"}],
    "markers": {"layer": "objects", "pairs": [{"dry": "basin", "wet": "basin_full"}]},
    "flood": {"variable": "flooded", "layer": "objects", "kinds": ["crate"], "avatar": true}
  }
}
```

A level places water as entities on `waterLayer`; the load settle spreads them,
so authoring one entity with the pool's whole volume at the source is enough:
`{"position": [1, 1], "kind": "water_1", "units": 18}`.

**Tolerance contract** (both engines must agree): a missing or non-object
`heights` makes the system **inert**. Height values that are not integers make
their ground kind a bank. A water cell whose `units` is missing or not an
integer contributes nothing, and a pool whose units sum to zero or less
vanishes. Gate, marker and flood entries without string kinds are ignored. A `seeps` entry that is not an object, or whose `rate` is not a positive
integer, disables seeps; seep kinds that are not strings are ignored. A
`siphons` entry that is not an object, whose `empty` or `running` kind is not a
string, or whose `rate` is not a positive integer (booleans do not count)
disables siphons; their kinds are then plain objects and do not block water. A
marker pair whose `over` is not a string, or whose `maxDepth` is not a positive
integer (booleans do not count), behaves as a plain `dry`/`wet` pair and ignores
`over`.
Water left on a cell that has become a bank cannot occur through gates, which
only close when dry; if a level authors it, that water's cell is skipped when
the pool's lowest cell is chosen.

**Reuse:** Game-agnostic. Nothing here knows about a particular game:
the pack names its own ground, water, gate and marker kinds.

---

### `tile_placement` (DSL 0.12)

Opt-in rigid, connected square tiles placed from a tray. It owns a dedicated
`piecesLayer` (default `pieces`); do not combine other writers on this layer.
Existing movement and transformation systems are unchanged.

Configuration:

- `size: [width, height]`: display canvas, matching the level board size.
- `pieces`: objects with unique `id`, registered entity `kind`, hex `color`, and
  connected, distinct local `cells: [[x,y], ...]`.
- `targets`: one or more lists of distinct board cells. Each must have the same
  area as all pieces together, and fit inside the canvas.
- Optional `markers: [{position:[x,y], color:"#RRGGBB"}]`: exact colour matches.
- Optional per-piece `pulse:[x,y]`: a marked local cell. Its orthogonal neighbours
  inside the active target toggle. Current lights are initial lights XOR the
  contributions of all currently placed pieces; removing or relocating a piece
  therefore reverses its old contribution, including overlapping effects.
- Optional `lights: {initial:[[x,y],...], target:[[x,y],...]}`: all omitted target
  squares are OFF. A complete tiling must also match the entire light pattern.
- Optional per-piece `edges: [{cell:[x,y], direction:0, symbol:"o"}]`:
  directions are 0 up, 1 right, 2 down, 3 left. Only exterior edges are authored.
  Every marked edge must face an equal symbol on a different piece; unmarked
  edges are unrestricted. Both the edge cell and direction rotate with the tile.
- Optional `maxMoved`: maximum distinct piece IDs relocated or removed after each
  stage transition. Further actions on an already moved piece are allowed;
  returning it to its old position does not refund the allowance. Undo restores it.

Actions (names configurable as `placeAction`, `removeAction`, `nextAction`):

- `place_piece`, parameters `piece`, `position:[x,y]`, `rotation:0..3`.
  Rotation is clockwise quarter turns, normalized to the top-left bounding-box
  anchor. No reflection. A placed piece can be relocated atomically; out-of-target,
  overlap, wrong-colour and over-budget placements are rejected without mutation.
- `remove_piece`, parameter `piece`, returns that tile to the tray.
- `next_target`, no parameters, requires the current stage to be complete.
  It retains all placements and resets the distinct-piece move allowance.
  Tiles outside the next target remain visible until moved.

Published variables use the system ID prefix: `placements` (piece ID to
`[x,y,rotation]`), `phase` (zero-based), `moved`, `filled`, `edgeErrors`,
`lightErrors`, `lights`, `fit`, `complete`. Missing placements/phase/moved mean
empty/zero/empty. Use `variable_threshold` on `<id>.complete == 1` to win.

`fit` means exact coverage using every piece plus all optional constraints;
`complete` additionally requires the last stage. Unpaired edges are allowed during
experimentation but prevent completion. Load settle and accepted actions rebuild
the dedicated piece layer and derived status. Undo, reset, preview and gold-path
playback use the normal engine pipeline.

The app uses a dedicated tray/placement widget only when this system is enabled.
Authoring tools must validate connected pieces, edge geometry, equal target area
and solvability. This extension is available on its prototype branch until merged;
stock engines from earlier versions do not implement it.

#### Optional linked movement, shape variants and free-space checks

These are separate opt-in extensions; packs omitting them keep their existing
placement behavior. `playArea: [[x,y], ...]` permits temporary assembly cells
outside the target. Completion still requires exact target coverage.

- `linkedMovement: {releaseCells: [...], requireMove: false,
  requireRelease: false}` joins pieces through matching numbered edges. Relocating
  or rotating any member transforms the whole connected component atomically,
  normalized around the selected piece's bounding-box anchor. Collisions or
  out-of-area members veto the whole action. Pieces over release cells disconnect
  from their neighbours. Removal cannot split a linked group elsewhere.
  Optional explicit completion requirements use the persistent variables
  `<id>.linkMoved` and `<id>.linkReleased`; Undo/Reset restore those values.
- Per-piece `variants: [{cells: [...]}, ...]`, with equal cell counts, enables
  geometry changes. `variantCells` lists workshop cells. The configured
  `changeAction` (default `change_piece`, parameter `piece`) cycles the form of a
  placed piece that covers a workshop, after collision checking. Placement records
  then include a fourth integer for the variant. `<id>.forms` stores active forms;
  removal resets that piece to form zero. Optional per-piece `requiredVariant`
  contributes to `<id>.formErrors` and completion. The client shows both forms and
  a Change form action. Ordinary pieces retain three-integer placement records.
- `freeSpace: true` requires every unoccupied cell of `playArea` to form one
  orthogonally connected component after placement, relocation or removal. An
  empty remainder is valid. `<id>.freeRegions` reports the component count.
  Blocked cells omitted from the play area are not counted as empty pockets.
- `limits: {moves: N, rotations: R}` enables whole-level action budgets.
  Successful place/remove/form-change actions spend one move. The configured
  `rotateAction` (default `rotate_piece`, parameter `piece`) spends a rotation
  and updates `previewRotations` without committing physical placement. Coupled
  previews include magnetic or echo partners. Place actions must use these
  orientations, preventing direct-rotation bypasses. `movesUsed` and
  `rotationsUsed` persist across targets; vetoes are free, Undo/Reset restore
  counters. Cancelling the held selection does not refund a Rotate press.
- `allowUnused: true` completes exact target coverage using any valid subset
  of the supplied pieces, rather than requiring every inventory entry. Existing
  connector/contact/form constraints still apply. All inventory ports and all
  configured echo partners must participate even when other inventory is unused.
  Spare inventory entries need no identifying tag. At each target transition,
  `transferRoster` records the placed members. Tray capacity counts absent roster
  members, excluding inventory that was already unused at transition.
- `neighborCounts: {pieceId: N, ...}` requires exactly N distinct other pieces
  touching each listed piece along cell sides in the completed arrangement.
  Several shared sides count once; corner contact does not count.
- `forbiddenContacts: [[pieceId, otherId], ...]` forbids side adjacency for
  listed pairs at completion. Intermediate incorrect contacts remain legal.
  These opt-in rules publish `neighborCounts` and `contactErrors` state and
  gate `fit`/`complete`; they do not prescribe positions or reject partial play.
- `echoLinks: [[pieceId, partnerId], ...]` defines disjoint pairs. Both may be seeded
  in the initial placement state, or the link activates when both are placed. A placement of either member translates
  both anchors by the same vector and applies opposite rotation deltas at their
  individual anchors. Both resulting footprints are checked, including overlap
  between partners. A failed move leaves placements and history unchanged.
  Active echo members cannot be returned to the tray; Undo/Reset remain available.
  Echo pair members must not also be magnetic or rotation-linked members;
  disjoint groups may coexist in one configuration.
- `echoSwap: true` enables `swapAction` (default `swap_echo`, parameter
  `piece`) for an active echo pair. It exchanges their bounding-box anchors,
  commits pending orientation previews, preserves each piece's current form,
  and spends one move when action limits are configured. Both resulting shapes
  are validated together; vetoes preserve state and history. Undo/Reset restore
  `echoSwaps`. Swaps are prohibited during slide-only transfers. This is an
  available move, not a hidden completion requirement.
- `rotationLinks: [[pieceId, partnerId], ...]` couples clockwise quarter turns
  across each connected component of the configured link graph. The configured
  `turnAction` (default `turn_piece`, parameter `piece`) turns every member, even
  members in the tray. Placed members retain their individual bounding-box anchors.
  Validate all resulting footprints before applying any change. A veto leaves
  orientations, placements and history unchanged. `<id>.orientations` persists
  rotations through removal; initial values come from per-piece `startRotation`
  (default zero). Place actions must use these current orientations so direct
  placement cannot bypass linked rotation. Optional `requirePairedTurn` requires
  a turn while two members are on the board, tracked by `<id>.pairedTurned`.

Presentation may optionally supply `targetLabels` (one display name per target),
`silhouetteMode` (hide non-playable background cells), `boardAccent` and
`targetFill` (hex colors), and `targetDecorations` (per-target lists of
`{position: [x,y], radius: number, color: hex}`). Decoration coordinates use
canvas cell units and have no effect on occupancy, clues or completion.

The dedicated placement surface is Flutter-only. Python benchmark images
show the logical board, without the tray or interactive target-preview dialog.
UI colors default to the application's Material color scheme. Theme palette
keys `placementSurface`, `placementSurfaceAlt`, `placementBorder`,
`placementText`, `placementMuted`, `placementPrimary`, `placementPrimarySoft`,
`placementWarning`, and `placementError` override these roles. Invalid color
strings use defaults.
`presentation.tilePlacement.labels` may override static control text using
the neutral English default as its key (for example `{"Target":"Reference"}`).
Malformed label values are ignored. Missing target names fall back to numbered
shapes. These settings affect presentation only.

#### Optional side-entry assembly

`insertion: {area: [[x,y], ...]}` permits temporary travel cells as well as target
cells. Every supplied cell must be inside the canvas. Completion still requires
exact target coverage and no tiles left in the travel area. Each piece supplies
`entrySide: 0..3`, meaning top, right, bottom or left of the board.

A tray placement must have a clear straight route to its assigned side in its
chosen orientation. The engine checks every intermediate footprint, clipping
only the cells beyond the canvas while testing entry or exit. Existing pieces
cannot rotate on the board; they may only translate along a clear horizontal or
vertical line. Removal checks the reverse route to the same side, so a blocked
exit vetoes Return until its lane is cleared. A removed piece can rotate freely
before reinsertion. Rejected actions preserve state and history.

This is opt-in, uses the existing place/remove actions, and is independent of
support and numeric goals. Authors must verify an assembly order; geometric
coverage alone does not prove insertability.

#### Optional bounded stage transfer

`transfer` applies only after advancing beyond the first target. Packs that omit
it retain free placement and removal. Supply:

- `area: [[x,y], ...]`: all permitted transit cells, within the canvas. Exact
  completion still requires the active target, not the larger transit area.
- `maxSteps`: total transfer budget. A board translation costs Manhattan distance;
  removal and replacement each cost one. Rejected actions do not consume budget.
- `maxRemovals` (default 1): cumulative tray removals per stage, not a limit on
  replacing a previously removed piece.
- `trayCapacity` (default 1): maximum pieces simultaneously absent from the board.
- `slideOnly: true`: board relocations preserve rotation and follow one horizontal
  or vertical line. Every crossed footprint must avoid walls and other pieces.
  A piece in the tray may rotate before replacement.
- `keepEdges: true`: every marked edge must remain matched after each accepted
  transfer action, including removal.

`<id>.transferSteps` and `<id>.removalsUsed` are published only when configured.
Advancing stages resets them; Undo restores their previous values. Authors must
verify a legal route, and must not assume a valid initial fit necessarily admits
a bounded transition. These flags do not compare against a hidden solution.

#### Optional placement constraints (DSL 0.12)

Additional opt-in rules are implemented by separate placement-constraint helper
modules in both runtimes. Neither flag changes packs that omit it.

- `rowTotals: [sumForRow0, sumForRow1, ...]` adds a numeric goal. Supply exactly one
  integer per canvas row and an integer `value` on every piece. Each occupied cell
  contributes its piece's value to its row. Rotation changes that distribution.
  Full coverage only wins when every row sum matches. Partial mismatches and
  overshoots are allowed while experimenting. `<id>.rowSums` and `<id>.rowErrors`
  are derived status variables, published only when this rule is configured.
- `columnTotals: [sumForColumn0, ...]` adds the corresponding column constraint.
  Supply one integer per canvas column and per-piece integer `value`. Each occupied
  cell contributes that value to its column. `<id>.columnSums` and
  `<id>.columnErrors` are derived only when configured. When both row and column
  totals are present, every total on both axes must match for completion. The
  placement view shows current/target counters along the two board margins.
- `support: true` requires a downward-contact path from every placed rigid piece
  to the canvas's bottom edge (`y = height - 1`). One contact supports the whole
  piece; overhangs are allowed. A piece above a supported piece is supported,
  including through multiple pieces. Sideways/diagonal contacts, internal holes
  and cycles without any floor path provide no support. Placement, relocation or
  removal that leaves any piece unsupported is rejected atomically. This is a
  support constraint, not automatic gravity: pieces stay at chosen coordinates.

The tray shows per-cell values, live current/goal row counters, and a brown floor
when configured. Valid-placement previews include support restrictions. Geometry,
lights, edge connections, undo and stage allowances retain their existing rules.

---

### 2.29 `trailing_body`

**Purpose:** Make a mover drag a body of variable length behind it: the
body always occupies exactly the mover's last `L`
positions (`L` read fresh from a variable every turn), sliding forward each
ordinary turn and growing by exactly one cell on a turn where the mover
consumes a growth-triggering entity. Unlike a permanent-trail mechanic,
cells behind the body's current tail end become walkable
again as the mover advances — nothing is blocked for the rest of the level.

**Phase:** `movement_resolution`, after the mover's own move has been
resolved in `action_resolution`.

Growth is detected **structurally**, not by comparing `lengthVariable`
across turns. A pickup rule (Recipe A, [05_rules.md](05_rules.md)) that
destroys the consumed entity and increments the length variable runs in
`cascade_resolution` — one phase *after* this system. Reading
`lengthVariable` in `movement_resolution` would therefore always be one
phase stale within the pickup's own turn: the increment wouldn't be visible
until the *following* turn, misattributing the growth to whatever ordinary
move happens next. Instead, this system checks the board directly, at the
mover's new cell, for an entity tagged `growthTriggerTag` on
`growthKindSource` — still present, since the rule that will destroy it
hasn't run yet this turn. `lengthVariable` is read fresh each turn only to
reconcile drift between it and the structural trail (e.g. a level that
starts the mover already carrying items) — never to detect this turn's own
growth.

**Events emitted:** `body_grown`, `body_segment_added`, `body_segment_freed`,
`body_segment_unloaded` (one per segment spliced out of the chain this turn
by landing on a matching unloader tile — see `unloadLayer` below), `tile_moved`
(one per persisting segment that shifted exactly one cell this turn — every
segment except a brand-new one joining, a lengthVariable-padded
placeholder, or one pulled forward past a same-turn unload — so the generic
rendering pipeline can glide the whole body in lockstep with the mover's own
step animation instead of snapping it to rest a phase late)

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `moverLayer` | string | `"objects"` | Layer holding the tracked mover, when `moverTag` is not the reserved value `"avatar"`. |
| `moverTag` | string | `"avatar"` | Tag identifying the mover entity. The reserved value `"avatar"` tracks `state.avatar` directly (ignoring `moverLayer`) — the common case, the player's own controlled character. Any other value scans `moverLayer` for the first entity carrying that tag, the same convention [`routed_motion`](#223-routed_motion) uses for its own movers, so a non-avatar actor (e.g. a scripted actor on the `actors` layer) can grow a trailing body too. |
| `lengthVariable` | string | required | Variable holding the current required body length. Read fresh every turn — the system never stores its own copy of "how long should I be." Used to reconcile drift (see Phase note above), not to detect this turn's growth. |
| `bodyLayer` | string | `"tail"` | Layer where segment entities are written/rewritten each turn. |
| `growthKindSource` | string | required | Layer to inspect at the mover's new cell each turn for a growth-triggering entity. |
| `growthTriggerTag` | string | `"pickup"` | Tag an entity on `growthKindSource` must carry to count as this turn's growth trigger. |
| `growthColorParam` | string | `"color"` | Per-instance param read off the growth-trigger entity to become the new segment's `{color}`. Falls back to the trigger entity's own `kind` string when the param is absent, so a game with a single body color can skip authoring it. |
| `segmentKindTemplate` | string | `"segment"` | Template combining a segment's fixed color with its per-turn recomputed shape into the entity kind written to `bodyLayer`, via the literal placeholders `{color}` and `{shape}`, e.g. `"tail_segment_{color}_{shape}"`. `shape` is one of `horizontal`, `vertical`, `corner_up_right`, `corner_right_down`, `corner_down_left`, `corner_left_up` — the six-sprite convention this system was designed against — but the template can point at any kind-naming scheme a pack likes, or omit `{shape}` entirely for a game that only needs one look per color. |
| `defaultSegmentKind` | string | none | Fallback **full kind string** (not a color) for a segment created without a structural growth event — used only to pad the body up to `lengthVariable` when the two disagree (typically a level that starts the mover already carrying items; unused when the mover always starts empty). Positions for this fallback are a best-effort placeholder (the mover's own starting cell, or the current tail's position for a mid-game reconcile) since no real trail exists to source them from. |
| `unloadLayer` | string | none | Layer to check each segment's new position against for a matching unloader tile. Omitted (the default) disables unloading entirely — a pack that never sets this pays nothing here and every segment behaves exactly as if the fields below didn't exist. |
| `unloadTag` | string | `"unloader"` | Tag an entity on `unloadLayer` must carry to act as an unloader. |
| `unloadColorParam` | string | `"color"` | Per-instance param read off a candidate unloader entity and compared against the segment's own color. A segment only unloads at a tile whose value here equals its own color. |

**Behavior**, each turn (only when the mover's position actually changed
this turn):

1. Resolve the mover's current position and the position it held at the
   start of this turn (tracked internally in state: the cell the mover
   just left).
2. Check `growthKindSource` at the mover's *new* position for an entity
   tagged `growthTriggerTag`. If found, this is a growth turn; the new
   segment's color comes from `growthColorParam` on that entity (or its
   `kind` as a fallback).
3. Shift positions: prepend the cell the mover just left to the ordered
   position list. On a growth turn, keep every existing position (nothing
   drops — "the body doesn't slide" on the turn it grows) and append the
   new color to the *end* of the color list, so the earliest-picked-up
   item stays closest to the mover and each later pickup joins further
   back — a new segment is appended at the back, it doesn't shove
   its way to the front. On an ordinary turn, drop the farthest (last)
   position, and leave the color list untouched — each existing segment's
   fixed color moves forward into the position the segment ahead of it
   just vacated, each segment pulling into the spot the segment ahead
   just left.
4. When `unloadLayer` is configured, check each segment's freshly-computed
   position against it: if an entity there carries `unloadTag` and its
   `unloadColorParam` value equals that segment's own color, splice the
   segment out of the chain entirely (not merely off the tail end) and emit
   `body_segment_unloaded` at that position. Every segment behind the
   spliced one is pulled forward to close the gap — each takes the position
   slot the removed segment (or, transitively, whatever was between it and
   them) would have occupied, so the chain stays contiguous: with
   Red → Yellow → Blue, unloading Yellow leaves Red → Blue connected
   directly, not Red<gap>Blue. This is purely structural — reconnection
   doesn't touch `lengthVariable` or any other variable, and does not by
   itself turn the unloader tile into anything else; a pack that wants the
   tile to do something once triggered (revert to a loader, become
   impassable, whatever) reacts to `body_segment_unloaded` with an ordinary
   rule, just as rules can react to other trailing-body events.
5. Reconcile the resulting length against `lengthVariable` — pad with
   `defaultSegmentKind` or trim from the tail — but only on a non-growth
   turn (see Phase note above for why).
6. Recompute every segment's shape from its up-to-two current neighbors
   (the mover, for the segment closest to it) and rewrite its entity kind
   via `segmentKindTemplate`, even for a segment whose position didn't
   change this turn — its shape can still change because a neighbor moved.
   A segment with only one real neighbor (the tail end) gets the straight
   shape (`horizontal`/`vertical`) matching that one connection. Every
   segment that persisted from before this turn *and* landed exactly one
   cell from its own previous position emits `tile_moved` from its own old
   position to its new one. A brand-new segment has no old position to
   emit from; a segment pulled forward past a same-turn unload has one, but
   it isn't one cell away, so neither animates — both simply appear at
   rest.
7. Clear `bodyLayer` at every position that fell out of the window this
   turn — the natural tail-end drop, and any position an unload just
   vacated.

**Interaction with `avatar_navigation`:** add `bodyLayer` to
[`avatar_navigation`](#21-avatar_navigation)'s `solidLayers`, and tag every
segment kind `solid`, so the mover cannot step onto its own body. No new
collision logic — this reuses `avatar_navigation`'s existing
`solidLayers` extension point.

**Reuse:** any game wanting a body or chain that trails a mover with a
length tied to a resource or pickup count, without a permanent-trail
mechanic's semantics.

---

### 2.30 `cargo_gate`

**Purpose:** Colored gate cells that only admit a mover travelling light. An
empty mover may enter any gate; a mover carrying cargo may enter only a gate
whose color matches every item it carries, and never with more than
`maxCargo` items. Elsewhere the cargo makes no difference. The cargo is the
body of a [`trailing_body`](#229-trailing_body) system — one item per body
segment, each with the color it was picked up with.

**Phase:** `action_resolution` — list it **before** the movement system it
guards (e.g. `avatar_navigation`): a refused move is vetoed, so the whole
turn is rejected and not spent, exactly like pressing into a `vetoLayers`
cell.

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `cargoSystem` | string | — (required) | Id of the `trailing_body` system whose body is the cargo. |
| `gateLayer` | string | `"ground"` | Layer the gate entities live on. |
| `gateTag` | string | `"cargo_gate"` | Tag identifying gate entities. Tag them `walkable` too if they are ground. |
| `gateParam` | string | `"color"` | Gate entity param holding its color, compared with each carried item's color. |
| `maxCargo` | int | `1` | Most items a mover may carry onto a gate. |
| `moveAction` | string | `"move"` | The action whose target cell is checked. |

**Algorithm:** for a `moveAction`, find the cell one step from the avatar in
the action's direction. If it holds a gate and the mover carries anything,
the move is allowed only when the number of items is at most `maxCargo` and
every item's color equals the gate's; otherwise emit `action_vetoed` and
`cell_blocked` (`position` = the gate cell, `kind` = `"cargo"`,
`guardKind` = the gate kind).

**Events emitted:** `action_vetoed`, `cell_blocked` on a refused move.

**Scope:** only the step onto a gate cell is checked. A body that is already
travelling across gates just follows the mover, and a pickup made while
standing on a gate is not re-checked, so levels should not put loaders on
gate cells. Only the avatar's own moves are checked; forced slides (e.g.
`directional_pusher`) are not.

**Reuse:** colored lanes, customs checkpoints, "one item only" doors — any
mechanic where what the mover carries decides where it may go.

---

### 2.31 `directional_pusher`

**Purpose:** Fixed-direction pusher tiles. A pusher is a board entity that
carries its own direction (up, down, left or right). When the avatar
arrives on the one cell the pusher points at — the first cell in the
pusher's direction, and no other — the avatar is shoved on in that
direction for free, travelling as far as the open corridor allows and
stopping one cell short of whatever blocks it. The push distance comes from
the level geometry, not from the tile.

**Phase:** `movement_resolution` (after the avatar's own step)

**Config:**

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `pusherLayer` | string | `"objects"` | Layer the pusher entities live on. |
| `pusherTag` | string | `"pusher"` | Tag identifying pusher entities. |
| `directionParam` | string | `"direction"` | Entity param holding the pusher's direction (`up`/`down`/`left`/`right`). |
| `stopLayers` | array of strings | `["objects"]` | Any entity on these layers stops the slide one cell before it. |
| `groundLayer` | string | `"ground"` | Layer checked against `validGroundTags`. |
| `validGroundTags` | array of strings | `["walkable"]` | The slide only continues onto ground carrying one of these tags. `[]` disables the check. |
| `crashLayers` | array of strings | `[]` | Moving hazards (e.g. `follower_npcs` actors). They never stop the slide short; instead the slide is judged against where each one *will be* after this turn's NPC resolution (see below). |
| `crashVariable` | string | `"caught"` | Variable incremented on a collision, for a `variable_threshold` lose condition. |
| `condition` | condition | none | Optional [rule condition](05_rules.md) gating the push. Evaluated against the `avatar_entered` event of the step onto the trigger cell, so it can use `variable`, `position_has_tag` and every other rule condition. |

**Algorithm:**

1. If the avatar did not change cell this turn, do nothing — standing on a
   trigger cell never fires a pusher; only arriving on it does.
2. Look for a pusher whose front cell is the avatar's cell: a pusher facing
   `d` must sit exactly one cell behind the avatar (at `position - d`).
   Neighbours are probed in the fixed order up, down, left, right; the
   first match wins. A pusher facing any other way — including one whose
   *back* is to the avatar — is ignored, as is every cell further down the
   pusher's line.
3. If `condition` is set and false, do nothing.
4. Step the avatar in `d` while the next cell is in bounds, non-void, has
   valid ground and holds no entity on any `stopLayers` layer. Each cell
   crossed emits `avatar_exited` + `avatar_entered` (with `direction`), the
   same per-cell shape `ice_slide` uses, so the renderer animates the slide
   cell by cell.
   Hazards on `crashLayers` move in the same turn as the slide, so each is
   met where it will be: its next cell is predicted with the same
   `patrol`/`clockwise` step prediction `avatar_navigation`'s
   `yieldingLayers` uses (an unpredictable hazard is assumed to stay put).
   Entering a cell the hazard is **leaving** is safe. The slide ends on a
   cell in a collision when a hazard **arrives on it, stays on it, or
   crosses head-on through it** (moves into the cell the avatar just
   left). The hazard's own system reports the arriving case when it moves;
   the pusher increments `crashVariable` for the other two, so a crash is
   never counted twice.
5. If the avatar moved, set its facing to `d` and emit `avatar_pushed`;
   after a collision, also emit `avatar_caught` (the same event
   `follower_npcs` emits for lethal contact, so crash effects and lose
   conditions keyed on it apply unchanged).

**Events emitted:** `avatar_exited`, `avatar_entered` (one pair per cell
crossed), `avatar_pushed` (`position` = final cell, `fromPosition` = trigger
cell, `pusherPosition`, `direction`, `distance`), `avatar_caught`
(`position`, `npcKind`, `npcId`) on a collision.

**Costs one action:** the push resolves inside the same turn as the step
that triggered it, so it never consumes extra budget however far it goes.

**No chaining:** the system runs once per turn in `movement_resolution`, so a
slide that ends on (or passes) another pusher's front cell does not fire it.
The player has to step onto that cell deliberately on a later turn.

**Pushers are not walkable by themselves:** tag the pusher kind `solid` and
list its layer in [`avatar_navigation`](#21-avatar_navigation)'s
`solidLayers` if the avatar must not drive onto the pusher tile.

**Interaction with `trailing_body`:** list `directional_pusher` *before*
`trailing_body` in `systems`, so the body system sees the avatar's final
position within the same phase. The body system does not know how to drag
a multi-cell body across a slide, so pair the two with a `condition` that
only allows pushes while the body is empty (for example with
`cargoCount == 0`). Do not place a growth pickup on a pusher's front cell:
the pickup's length increment only lands in the cascade phase, after the
push has already been decided.

**Reuse:** conveyor-style launch pads, air vents, one-way shoves, "no
control" traversal segments — anything where stepping next to a directed
tile throws the mover down a corridor.

---

## 3. System Summary Table

| System | Type | Phase | Primary Action |
|--------|------|-------|---------------|
| Avatar Navigation | `avatar_navigation` | `action_resolution` | `move` |
| Push Objects | `push_objects` | `movement_resolution` | (automatic on move into pushable) |
| Rigid Tile Placement | `tile_placement` | `action_resolution` + load settling | configured place/remove/next actions |
| Sliding Blocks | `sliding_blocks` | `action_resolution` | `move(position, direction)` |
| Elastic Block | `elastic_block` | `action_resolution` | `move(direction)` |
| Line of Sight | `line_of_sight` | `cascade_resolution` | event-triggered detection |
| Flank Capture | `flank_capture` | `cascade_resolution` | event-triggered bracket capture |
| Support Collapse | `support_collapse` | `action_resolution` + `cascade_resolution` (+ `npc_resolution` with `strain`) | configurable sever verb (`position` or `direction`); optional load limits |
| Portals | `portals` | `movement_resolution` | (automatic on portal entry) |
| Slide Merge | `slide_merge` | `action_resolution` | `move` |
| Queued Emitters | `queued_emitters` | `cascade_resolution` | (event-triggered) |
| Gravity | `gravity` | `cascade_resolution` | (automatic after state changes) |
| Trailing Body | `trailing_body` | `movement_resolution` | (automatic on mover movement) |
| Cargo Gate | `cargo_gate` | `action_resolution` | vetoes a `move` onto a gate the cargo doesn't fit |
| Directional Pusher | `directional_pusher` | `movement_resolution` | (automatic when the avatar arrives in front of a pusher) |
| Overlay Cursor | `overlay_cursor` | `action_resolution` | `move` |
| Region Transform | `region_transform` | `action_resolution` | `rotate`, `flip`, `diagonal_swap` |
| Flood Fill | `flood_fill` | `action_resolution` | `flood` |
| Anchor Point | `anchor_point` | `action_resolution` | configurable |
| Coupled Actors | `coupled_actors` | `action_resolution` | `move` (configurable via `moveAction`; any accepted action when `tape` is set) |
| Individual Actors | `individual_actors` | `action_resolution` | `tap_cell` + `move` (configurable) |
| Terrain Skip | `terrain_skip` | `cascade_resolution` | event-triggered actor transport across tagged terrain |
| Terrain Edit | `terrain_edit` | `action_resolution` | `place` (configurable via `action`) |
| Sonar | `sonar` | `npc_resolution` | (automatic every turn; writes distance readings to variables) |
| Balance Regions | `balance_regions` | `npc_resolution` | (automatic every turn; also settles at load) |
| Follower NPCs | `follower_npcs` | `npc_resolution` | (automatic once per turn) |
| Beam | `beam` | `action_resolution` (select/fire) + `npc_resolution` (trace) | `tap_cell` + `fire(direction)` (configurable) |
| Cell Rotation | `cell_rotation` | `action_resolution` | `rotate_cell` (configurable) |
| Routed Motion | `routed_motion` | `npc_resolution` | (automatic once per accepted turn) |
| Turn Cycle | `turn_cycle` | `action_resolution` + `npc_resolution` | configured accepted actions |
| Fill Spill | `fill_spill` | `action_resolution` (gates) + `npc_resolution` (settle) | `move` into a gate or running siphon; water settles every turn and at load |
| Rigid Pivot | `rigid_pivot` | `action_resolution` | `pivot_cw`, `pivot_ccw`, `swap_ends`, `toggle_length`, `grab_drop` |

### Rigid Pivot

Place one anchor and one tip on the actor layer in the same row or column.
The arm is the implied straight segment between them. Each pivot holds the
anchor fixed and turns the tip by 90 degrees at its current length. The
destination must be in bounds and clear of blocking obstacles. Blocking and
pushable obstacles also stop the pivot inside the rectangle bounded by the
anchor and the old and new tip positions, excluding those three positions.

- `swap_ends` exchanges the endpoints when the tip is unloaded and stands on
  ground that permits anchoring.
- `toggle_length` works when the anchor is on a length pad. A regular pad
  extends length one to `extendedLength` and retracts other lengths to one.
  A three-cell pad toggles between one and three and takes precedence when
  both tags match. The new tip must be in bounds. Blocking and pushable
  obstacles at the new tip or in newly reached cells prevent the change.
- `grab_drop` picks up a carryable object at the tip from the obstacle layer
  and changes the tip to its loaded kind. Using the action again puts the
  object back at the tip if the obstacle cell is empty and its ground permits
  anchoring. Carrying and dropping preserve the object's parameters. A loaded
  tip can pivot and change length. It cannot push a crate
  or pivot onto another carryable object.
- An unloaded tip that pivots onto a pushable object pushes it one cell
  tangentially in the direction of rotation. The push must stay in bounds
  and avoid the anchor, blocking obstacles, and other pushables. The destination
  must be empty on the obstacle layer for a push that leaves the crate in play.
  An object with a blocking tag stops the pivot even if it is pushable. If the push
  destination has a fill tag and the result kind exists, the object is
  consumed and the ground there becomes the result kind.
- A rotating arm on the obstacle layer pairs with a matching cardinally
  adjacent post. Give each arm a single matching neighbor. Synced arms turn
  with each player pivot, reverse arms turn in the opposite direction, and
  posts stay fixed. An arm without a matching neighbor stays in place. A
  destination outside the board, on a player endpoint, or occupied by a
  different obstacle kind normally vetoes the pivot. Rotating arms cannot
  share a destination. The tip's destination must be empty on the actor layer
  whenever it moves to a different cell.

Declare the actions the level uses as parameterless commands. These fields
belong in the system's `config` object.

| Field | Default | Meaning |
|---|---|---|
| `actorLayer`, `obstacleLayer`, `groundLayer` | `actors`, `objects`, `ground` | Layers for endpoints, obstacles and carryables, and terrain respectively. |
| `anchorKind`, `tipKind`, `loadedTipKind`, `coreKind` | `anchor`, `tip`, `tip_loaded`, `core` | Entity kinds for the fixed endpoint, free endpoint, loaded tip, and carryable object. |
| `pivotCwAction`, `pivotCcwAction`, `swapAction`, `toggleLengthAction`, `carryAction` | `pivot_cw`, `pivot_ccw`, `swap_ends`, `toggle_length`, `grab_drop` | Action IDs for the five commands. |
| `blockedByTags`, `pushableTags` | `["solid"]`, `["pushable"]` | Obstacle tags for blocking and pushing. |
| `noAnchorTags` | `["chasm"]` | Ground tags that prohibit anchoring or dropping a carried object. |
| `lengthPadTags`, `lengthPad3Tags`, `extendedLength` | `["length_pad"]`, `["length_pad_3"]`, `2` | Regular and three-cell ground pad tags, and the regular pad's positive extended length in cells. |
| `fillTargetTags`, `fillResultKind` | `["chasm"]`, `bridge` | Ground tags that accept a pushed object and the replacement ground kind. |
| `syncPostKind`, `syncArmKind` | `sync_post`, `sync_arm` | Post and arm kinds for same-direction rotation. |
| `reversePostKind`, `reverseArmKind` | `rev_post`, `rev_arm` | Post and arm kinds for opposite-direction rotation. |

Optional `rigid_pivot.keyGateLinks` is a list of `{socket: [x,y], cells: [[x,y], ...]}`
bindings. A configured `coreKind` entity resting on the socket opens every linked
cell; taking it closes them. `keyGateClosedKind` and `keyGateOpenKind` name the
solid and passable entity variants (defaults `gate_closed` and `gate_open`).
Give the closed kind a blocking tag. Linked cells must contain one of these kinds.
Their other instance parameters are preserved. Gate state settles at load and
after carry/drop. A pickup that would close a gate onto either endpoint or the
current arm segment is rejected transactionally, spending no move. Pushes cannot
overwrite an open gate frame. Empty links preserve ordinary pivot behavior.
In the Flutter app, `keySocketKind` (default `key_socket`) selects the marker
kind for socket indicators. The engine uses the link's socket coordinates.

Optional `rigid_pivot.unsafeAnchorVariable` changes a swap onto `noAnchorTags`
ground from a veto into an accepted placement that writes `1` to the named
variable. Pair it with a `variable_threshold` lose condition for terminal
unsafe anchoring. Ordinary tip contact remains allowed. Omitting the field
retains transactional rejection; preview and undo retain their normal isolation.

Optional `rigid_pivot.sweepHazardTags` and `sweepHazardVariable` detect tagged
ground inside a pivot's swept quadrant, excluding the anchor and the old/new
tip positions. Contact accepts the action and writes `1` to the variable;
pair it with a `variable_threshold` lose condition. Resting endpoints and
swaps remain safe. Omit these fields to preserve ordinary pivot behavior.

When `rigid_pivot.rotatingContactVariable` is configured, a pivot that detects
contact with a linked rotating arm sets the named variable to `1` and emits
`rotating_arm_contact` with the contact cell as its `position` and
`impactPosition`. The event's `motions` list describes the swings into
the collision using `layer`, `from`, `to`, and `pivot` fields. Pair the
variable with a `variable_threshold` lose condition to make the impact terminal.
The contact leaves the board in place. A later clear pivot can move the arm
even if the contact variable still holds `1`.

Optional `rigid_pivot.rotatingArmsConsumePushables` removes the rotating arm
and the pushable object when the arm rotates into its cell. The fixed post
stays in place. The pivot emits `rotating_arm_crate_impact` at the impact cell.
Contact with an actor endpoint retains its normal behavior.

Set `hazardTags` (a list of ground tags) and `hazardVariable` (a variable name)
to count actors resting on matching ground when state is derived. By default
the system counts the configured anchor, tip, and loaded tip kinds. A nonempty
`hazardActorKinds` list replaces that set. Use a `variable_threshold` lose
condition to make contact terminal. The count checks settled actor positions.

**Demoted to rule recipes** (see [05_rules.md §9](05_rules.md)): single-slot inventory, consumable interactions, liquid transitions. These use the standard event–condition–effect primitives and no longer require dedicated engine systems.

---

## 4. System Combinations by Game Type

### Flag-style games (avatar navigation puzzles)
`avatar_navigation` + `push_objects` + `portals` + inventory/consumable/liquid rule recipes

### Sokoban-style games with recall mechanic
`avatar_navigation` + `push_objects` + `anchor_point` + object-on-target rule recipe

### Number-style games (slide and merge)
`slide_merge` + `queued_emitters` + `gravity` (with `sequence_match` goal)

### Number-style with diagonal swaps
`slide_merge` + `overlay_cursor` + `region_transform` (diagonal_swap op) (with `sequence_match` goal)

### Direct sliding-block escape games
`sliding_blocks` (with `multiCellObjects` and a `variable_threshold` escape goal);
optionally add `line_of_sight` and rules for remote interactions.

### Elastic-footprint games
`elastic_block` (with one rectangular `multiCellObject`, optional pushable
obstacles, and a `variable_threshold` completed-target goal).

### Transformation-style games (pattern matching)
`overlay_cursor` + `region_transform` (rotate + flip ops) + `flood_fill`

### Live route-planning games
`cell_rotation` + `routed_motion` with `all_cleared` on the mover tag. Add
`turn_cycle` plus a configured local route gate for time-based signals. Use
`max_actions` for stop-at-break route planning, or a `variable_threshold` on
the failure counter for crash-style single-step traffic.

### Hybrid games
Any combination of the above. The system architecture supports free composition as long as there are no conflicting action handlers.

---

## 5. Reserved System Types (v1+)

These types are reserved for future built-in systems:

- `line_push` — push entire rows/columns
- `multi_slot_inventory` — carry multiple items
- `timers` — turn-count-based triggers
- `collectibles` — collect N of M items
- `rule_tiles` — Baba-Is-You-style mutable rule objects
- `rotate_flip_board` — rotate/flip the entire board (not just an overlay region)
- `spawners` — periodic entity spawning

## `state_network` — synchronous state and sampled observations

An opt-in finite boolean network. Configuration is trusted engine data; only its
explicit public projection is player-facing. Both engines implement the same
order: apply a control, synchronously update on a pulse, sample the selected
output, check completion/exhaustion, project public variables and board indicators.

Configuration fields:

- `inputs`: unique input identifiers. Every pulse control supplies every bit.
- `nodes`: `{id, op, inputs, initial?}`. `copy`, `toggle`, `not` take one input;
  `and`, `or`, `xor` take two. Sources name an input or node. Initial bit defaults
  to zero. Nodes read **old** node outputs and the pulse's new input bits.
  Declaration order has no effect; feedback reads the previous tick.
- `counter2` and `counter3` are one-input node operations: their private phase starts
  at zero, advances modulo 2/3 on a high feed, and emits 1 only on the wraparound
  cycle. A low feed preserves phase and emits 0. Phase advances while clamped.
  `latch` takes `[set, reset]`, holds its old bit without either input, and gives
  reset priority. Its visible memory is an ordinary node bit.
- `parkCounters`: optional boolean, default false. When true, completion also
  requires every counter phase to be zero; ordinary `safe` only checks bits.
- `energy`: positive integer shared by pulses and transactions.
- `probes`: public socket name → node identifier; `initialProbe` selects a socket.
- `controls`: action id → `{type, ...}`. `pulse` supplies `inputs`; `probe` selects
  socket `target`; `clamp` selects node `target` (empty string releases it);
  `commit` names a transaction `target`. Unmapped actions are left to other systems.
- `tasks`: transaction name → `{requires: {node: bit}, closes?: [socket], after?: [transaction]}`.
  `after` lists public prerequisites; attempting a transaction before them is
  rejected without cost. Prerequisite identifiers must name declared transactions.
  Commit spends one energy without pulsing, then checks current output conditions.
  Failure is terminal and **accepted**, never a secret-dependent veto. Success
  records the transaction and permanently closes its listed sockets. Duplicate
  commits and closed-socket selection are rejected based only on public state.
- `safe`: required **internal** bits at completion. A clamp cannot fake safety.
- `readouts`: public field → variable name. Available fields are `energy`,
  `probe`, `clamp`, `reading`, `sample`, `journal`, `complete`, `failed`,
  `input_<input>`, `done_<transaction>`, `open_<socket>`. Private runtime names are reserved.
- `indicators`: `{field, layer, position, kinds}` projects public fields onto
  board entities. `kinds` maps stringified public values to entity kind ids.
- `labels`: optional presentation vocabulary; engines ignore it. Keys `task`,
  `energy`, `input`, `node`, `probe`, `pulse` and `clamp` name those concepts in
  the app's generic network controls, each with an optional `<key>Plural`.
  Defaults are neutral ("task", "energy", "input", "node", "probe", "step",
  "hold"). A task may also carry a `label` used as its title. Example:
  `{"task": "inspection", "energy": "charge", "input": "switch", "inputPlural": "switches"}`.

`readouts` decide which public fields become level variables (for goals, lose
conditions, `ui.readouts` and agent observations). The app's own network
controls do not depend on them: they read every public field through
`publicView` (`public_view` in Python), which returns the same values the
projection uses without modifying state. A loss is explained as a network
failure only when its reason is the `variable_threshold` on the variable
`failed` is copied to; a pack's `loseDescriptions` entry still takes precedence,
and losses caused by other systems keep their own text.

A clamp forces an output low immediately, including what downstream nodes read,
without resetting memory; the node still updates on every pulse. Moving a probe
or clamp is unpowered and does not refresh a reading. Sampling happens only after
a pulse; `sample` records the socket that produced the last reading, independently
of current selection. `reading=-1` means no sample or a closed socket. `journal`
records each powered input, clamp position and sample, plus transaction outcomes.
The internal runtime map `__network_<system id>` participates in undo/state copies
but must never be serialized as a player observation. Only declared public readouts
and projected board cells should be exposed. Events contain no hidden values.

All transactions complete plus safe internal bits sets `complete=1`. A failed
transaction or exhaustion without completion sets `failed=1`. Declare normal
`variable_threshold` goals/lose conditions over their projected variables. Winning
on the last energy unit is allowed. Configure positive budgets and at least one
nontrivial obligation; no automatic initial-state victory is evaluated here.

For restricted observations, use `ui.restrictedInformation: true` and explicit
public rules listing permitted component/wiring alternatives. This suppresses app
undo, hints and action previews; Solve still walks the authored solution, as an
assisted attempt that earns no progress. Restart begins another attempt. This is
an interface boundary, **not** protection against inspecting downloaded assets,
engine configuration, debugger, trusted previews or full state. Evaluated agents
must receive only observations/actions, without source, solutions or state dumps.
Validate a single observation-dependent strategy across all permitted models;
separate full-state solutions do not prove player solvability. Include the model
identity in verifier memoization even when current node values coincide.
