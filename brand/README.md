# Goober Swarm logo and icons

Two versions: **light** (flat colours) for light backgrounds and **dark** (glowing) for dark ones. All logos have a
transparent background. Don't use the dark logo on a light background: its light rays leave patches there.

| Files | What |
|---|---|
| `logo-light.png`, `logo-dark.png` | Still logo, 1024 px |
| `logo-*-animated.avif` | Animated logo, 512 px, 24 frames a second, loops |
| `logo-*-animated-256.avif`, `.webp` | The same at 256 px, for headers. WebP (12 frames a second) is for browsers without AVIF |
| `icons/` | Web and installed app. `icons/dark/` has the same files with the dark logo, except the one-colour icon |
| `android/` | Launcher icons for a native app: copy `res/` into `app/src/main/`. `play-store-512.png` is for the store |

The animated files have the same framing as the still logo, so one can replace the other without a jump.

## Logo in a page

Follows light and dark mode, and stands still for people who asked their device for less motion:

```html
<picture>
  <source media="(prefers-reduced-motion: reduce) and (prefers-color-scheme: dark)" srcset="logo-dark.png">
  <source media="(prefers-reduced-motion: reduce)" srcset="logo-light.png">
  <source media="(prefers-color-scheme: dark)" type="image/avif" srcset="logo-dark-animated-256.avif">
  <source media="(prefers-color-scheme: dark)" type="image/webp" srcset="logo-dark-animated-256.webp">
  <source type="image/avif" srcset="logo-light-animated-256.avif">
  <img src="logo-light-animated-256.webp" width="128" height="128" alt="Goober Swarm">
</picture>
```

A page that is always dark, such as the website and the web app today, uses the dark files only.

## Icons in a page

```html
<link rel="icon" href="icons/favicon.ico" sizes="16x16 32x32 48x48">
<link rel="icon" href="icons/icon-192.png" type="image/png" sizes="192x192">
<link rel="apple-touch-icon" href="icons/apple-touch-icon.png">
```

In the web app manifest. An installed app has one icon for both modes, and the light one is the default because its
fewer, larger faces are easier to see when small:

```json
"icons": [
  {"src": "icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
  {"src": "icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
  {"src": "icons/icon-maskable-192.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
  {"src": "icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
  {"src": "icons/icon-monochrome-512.png", "sizes": "512x512", "type": "image/png", "purpose": "monochrome"}
]
```

Tile colours: light `#F6F6F1`, dark `#17171C`.
