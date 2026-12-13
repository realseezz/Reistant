# Project Design Notes (Adachi Rei Desktop Assistant)

1. **Emotion Policy (`idle`, `happy`, `working`, `warning`):**
   - Emotions reflect overall operation outcome and system health, never the theme of an action (`sleepy` removed).
   - `warning` is strictly reserved for critical confirmations (`requires_confirm=True`), real OS/permission/runtime errors, and high resource thresholds.
   - Minor validation or empty inputs (empty note, empty form field, empty clipboard, etc.) must use `idle`, never `warning`.
2. **Adachi Rei Persona & Legal:**
   - Tone: literal, analytical, mechanical (`HCI3-P0`), helpful, zero emojis anywhere in UI or responses.
   - Non-commercial unofficial fan/utility project; character rights belong to Missile (みさいる). No copyrighted art/voicebanks bundled.
3. **Architecture & UI:**
   - OS logic isolated in `platform_layer/`; reuse shared helpers and `ActionDispatcher` hooks for Phase 2 / Easter eggs.
   - Keep zero idle CPU/RAM waste; background work runs off the UI thread.
   - Preserve responsive 2-col -> 1-col reflow and natural `minimumSizeHint()` no-clip window bounds.
