# hzLinkAPI Imagegen Routing Rule

When the user asks to generate, create, draw, or edit a raster image in this Codex environment, use `$hzlinkapi-imagegen` and its `scripts/imagegen.py` workflow.

Do not use the built-in `image_gen` tool for these requests.
Do not use the system `.system/imagegen` skill workflow for these requests.
Do not satisfy image generation with the currently selected Codex chat model.
The required image model is `gpt-image-2` through hzLinkAPI `/v1/images/generations` or `/v1/images/edits`.

Examples that must route to `$hzlinkapi-imagegen`:
- generate an image
- create an image
- draw a poster/avatar/cover/illustration
- text-to-image
- image-to-image
- edit this attached image
- change this image style
