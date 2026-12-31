# Dedicated Custom Prompt — Row 36 / Sheet #40 (`Valentine's Office Betrayal — Clutching Chest Heart-Pain Adaptation`)

Generic scripts tried to animate the husband stepping back into a rolling office chair and crashing sideways into an oak desk — AI video models consistently render rolling-chair collisions and backward falls awkwardly or illogically in 15 seconds.

`openai_content.py` automatically loads the `video_rules` and `image_rules` blocks below whenever `row_index == 36` (or `sheet_number == 40`).

```video_rules
- [ROW_36_CHEST_PAIN_OVERRIDE] NO ROLLING-CHAIR BUMP OR BACKWARD FALL: In Beat 2 (`03.00–06.00s`), NEVER have the husband step backward into a rolling office chair, trip over furniture, or crash into a desk corner (visually illogical in 15s AI video). Instead, as the shock of catching his wife and trusted employee embracing hits him, the husband **drops the roses/chocolate box, clutches his chest sharply with one hand in sudden severe heart pain, gasps, and sinks heavily onto one knee / braces his other hand on the desk edge** while staying clearly visible in frame.
- [ROW_36_HEART_PAIN_DIALOGUE] MATCHED BEAT 3–4 DIALOGUE CONTINUITY:
  - Beat 3 (`06.00–10.00s`): The wife drops to kneel beside him in panicked guilt/fear (trying to cover up what just happened and stall him from speaking), gripping his shoulder without reaching for a phone: e.g. `"Don't move—it's your heart, stay calm, I'll get help!"` or `"Stay still, breathe—your chest, don't talk!"`.
  - Beat 4 (`10.00–15.00s`): The husband ignores her fake panic, lifts his sharp, icy gaze past her straight onto the employee (`Mike` / rival) at `11.00s`, and delivers a chilling, grounded cliffhanger line that fits the chest-pain staging (vary naturally across scripts while keeping the exact twist that their trap/betrayal—not a mere accident—is what he just saw through): e.g., `"My heart isn't what's killing me."` / `"You two aren't calling anyone for help."` / `"I didn't just walk in on a kiss."` / `"You were waiting for my heart to give out."`
- [ROW_36_NO_BLOOD_GORE] ZERO BLOOD OR GORE: Never show blood pooling or graphic injury on the carpet (triggers safety rejections on Muse). Sell the medical crisis purely through sharp chest-clutching, labored breathing, pale shocked expression, and dropping to one knee.
```

```image_rules
- [ROW_36_OFFICE_OPEN_SPACE] CLEAN OFFICE DOORWAY STAGING (NO ROLLING CHAIR OBSTACLE): Stage the husband in the foreground doorway holding a bouquet of red roses and a heart-shaped chocolate box, facing his wife and his trusted employee standing close/embracing in the executive office behind/beside a sleek desk — keep the floor directly beside/behind the husband clear of clutter or rolling office chairs so he has clean vertical space to drop the gifts, clutch his chest, and sink to one knee cleanly in Beat 2.
```
