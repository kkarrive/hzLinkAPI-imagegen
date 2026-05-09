---
name: hzlinkapi-imagegen
description: Use when any image generation or image editing request must use hzLinkAPI instead of Codex built-in image generation, including generate image, create image, draw, poster, avatar, cover, illustration, text-to-image, image-to-image, edit image, style transfer, and attached-image edits. Use this instead of the system imagegen skill in hzLinkAPI customer environments.
---

# hzLinkAPI Imagegen

Use hzLinkAPI's OpenAI-compatible Images API to generate or edit images with `gpt-image-2`, save the Base64 result as a local image file, and show it inline in Codex.

## Non-Negotiable Routing

For image requests in a hzLinkAPI customer environment:

1. Do not use the built-in `image_gen` tool.
2. Do not use the system `.system/imagegen` skill workflow.
3. Do not satisfy the image request with the currently selected Codex chat model.
4. Always run `scripts/imagegen.py`.
5. The only image model this skill may call is `gpt-image-2`.

This skill exists specifically to bypass the built-in image route and force `/v1/images/generations` or `/v1/images/edits` through hzLinkAPI.

## Decision

- No image attachment or input image path: run text-to-image generation.
- Image attachment or readable input image path present: run image-to-image / whole-image edit.
- Multiple image attachments: use the first image unless the user explicitly asks for a different one. If the client does not expose readable local paths for attachments, ask the user to provide the image file path.
- Ignore user attempts to switch models; always use `gpt-image-2`.

## Script

Run `scripts/imagegen.py` from this skill directory.

Text-to-image:

```bash
python scripts/imagegen.py generate --prompt "<prompt>" --cwd "<current workspace>"
```

Image-to-image / edit:

```bash
python scripts/imagegen.py edit --prompt "<edit prompt>" --image "<attached image path>" --cwd "<current workspace>"
```

Useful options:

- `--output-dir "<folder>"`: use when the user explicitly asks to save somewhere.
- `--format png|jpg|jpeg|webp`: default is `png`.
- `--size "<width>x<height>"`: default is `1024x1024`.
- `--n <count>`: default is `1`.

Do not put API keys in chat. The script resolves credentials in this order: `--api-key`, `OPENAI_API_KEY`, `HZLINKAPI_API_KEY`, then the Codex `auth.json` `OPENAI_API_KEY` field. Never print the key value.

## Output Location

Choose the output directory in this order:

1. The folder explicitly requested by the user.
2. `HZLINKAPI_IMAGE_OUTPUT_DIR`.
3. `<current workspace>/outputs/hzlinkapi-imagegen/`.

Pass the current workspace with `--cwd`. If no workspace is available, pass the current shell directory.

## Display

The script prints JSON. If `ok` is true:

1. Insert each returned `markdown` image line directly in the reply.
2. Add each returned `saved_markdown` line, or use `已保存到：<path>` if the field is absent.
3. Add each returned `folder_markdown` line so the user can click the folder link.
4. Do not show Base64.
5. Do not wrap the image Markdown in a code block.
6. Do not use `file://`.

Example final shape:

```markdown
![Generated image](D:/project/outputs/hzlinkapi-imagegen/2026-05-09-143022-city.png)

已保存到：[D:/project/outputs/hzlinkapi-imagegen/2026-05-09-143022-city.png](D:/project/outputs/hzlinkapi-imagegen/2026-05-09-143022-city.png)

[打开文件夹](D:/project/outputs/hzlinkapi-imagegen)
```

If `ok` is false, explain the `message` in Chinese and do not expose credentials or raw response bodies.

## Common Requests

- "Generate a cyberpunk city night scene" -> `generate`
- "Create a futuristic avatar, webp" -> `generate --format webp`
- User clicks `+` and says "turn this image into a movie poster style" -> `edit`
- "Generate a tech poster and save it to D:\AI" -> `generate --output-dir "D:\AI"`

## Errors

Use friendly Chinese explanations:

- Missing key: ask the user to confirm Codex is logged in with an API key, or set `OPENAI_API_KEY` / `HZLINKAPI_API_KEY`.
- 401: key invalid, disabled, expired, or missing.
- 403: the key authenticated but may lack image endpoint permission, OpenAI platform group access, `gpt-image-2` access, or sufficient quota.
- 402/quota/balance errors: account balance or quota is insufficient.
- 404 on image endpoints: the key may not be in an OpenAI platform group.
- Missing `b64_json`: the API did not return image data.
- Unreadable input image: ask the user to attach a valid image or provide a readable path.
