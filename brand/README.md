# The logo

<img src="logo.svg" alt="Odin" width="420">

Heavy uppercase `ODIN` with capsule-slit `O` and `D`, ultra-black `N`, and the `I` replaced by a bold-rooted symmetrical S-curved trident emblem.

## Files

| File | Use it for |
|---|---|
| `logo.svg` | The `OD[Trident]N` wordmark. The first choice where there is room. |
| `mark.svg` | The trident mark alone, where the name is already nearby. |
| `icon.svg`, `icon.png` | App icons, avatars and favicons. The PNG is 512 × 512. |
| `card.png` | Link previews, 1280 × 640. |

`logo.svg` and `mark.svg` have no background. All shapes are pure vector `<path>` outlines, so no fonts are required to render them.

The pictures in the main README are in `docs/assets`.

## Colours

| | Hex | |
|---|---|---|
| Nordic Gold | `#d99b26` | The logo, trident mark, and what should stand out |
| Obsidian | `#0e0e0e` | Backgrounds and app icon plate |
| Off-White | `#f4f1ee` | Text on dark |
| Warm Grey | `#a39b97` | Quieter text on dark |

## Do

- Put it on Obsidian (`#0e0e0e`), Off-White (`#f4f1ee`), or a calm neutral surface with strong contrast.
- Leave space around it at least as wide as half the trident shaft width.
- Keep `logo.svg` at least 120 pixels wide, and `mark.svg` at least 16. Below 120, use the mark.
- Where only one colour can be printed, make all of it black or all of it white.

## Don't

- Stretch, tilt or outline it, or add shadows and gradients.
- Detach or recolour the outer prongs separately from the central shaft.
- Replace the trident in the wordmark with a plain letter `I` and call it the logo.

## In the browser

The window uses the trident mark on empty tabs and error pages, the `OD[Trident]N` logo on the new-tab page and in Settings, and the rounded app icon for the desktop. All of them come from the files here; `ui/ui_tests.blood` and `tools/rebrand_check.py` verify parity.

Its colours live in `ui/interface.blood`: obsidian and off-white neutrals with warm greys between them. Nordic Gold stays rare: the logo, loading bar, badge, and address-bar caret. Focus rings remain monochrome ink.

## In a README

```html
<img src="brand/logo.svg" alt="Odin" width="420">
```
