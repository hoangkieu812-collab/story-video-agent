# Prompt Specifications Index (On-Demand Loading)

To minimize agent tokens and prevent cross-mode rule bleed, load ONLY the file needed for the active stage and mode:

1. **Hook Rewrite & Full Novel (always shared):** [prompt_story_and_hook.md](./prompt_story_and_hook.md)
2. **Video Scripts & Frame-0 Images (load ONLY ONE matching `--mode`):**
   - **`15s` mode (default, `SV20` -> `SV3 720p`):** [prompt_video_15s.md](./prompt_video_15s.md)
   - **`20s` mode (archived/on-request only, `SV20` -> `SV4`):** [prompt_video_20s.md](./prompt_video_20s.md)
