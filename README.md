# Atlas Hero

A free Blender add-on for colouring low poly models with one small texture.

Every colour on the model lives in a single colour atlas as a swatch. You paint faces by putting them on a swatch, so changing a swatch recolours every face that uses it. Each swatch also carries roughness, metallic, glow and opacity, which makes the result a full PBR material that exports cleanly to a game engine.

## Install

Atlas Hero needs Blender 4.2 or newer.

1. Download `atlas_hero-x.y.z.zip` from the [latest release](https://github.com/KeelanJon/atlas-hero/releases/latest). Do not unzip it.
2. In Blender, open Edit > Preferences > Get Extensions.
3. Open the menu at the top right and choose Install from Disk, then pick the zip.

The panel is in the 3D Viewport sidebar (press N), on the Atlas Hero tab.

## Quick start

1. Select your model and click **New Atlas**, or **Build Palette** to start from a set of materials such as metal, cloth and skin.
2. Pick a swatch and click **Paint Whole Object**, or go into Edit Mode, select faces and click **Paint Selected Faces**.
3. Click **Auto Shade** to add light and shadow from the shape of the model.
4. Change any swatch colour and watch the model update.
5. Click **Export Textures** when you are done.

## Features

### Painting

- **Paint Bucket**: a viewport tool. Click fills, Shift drag paints face by face, Ctrl click picks the swatch under the mouse. Fill modes are Piece, Same Colour, Linked and Face.
- **Palette at the cursor**: press Shift Q in the viewport to pick a swatch at the mouse.
- **Viewport palette**: an optional row of swatches in the corner of the viewport.
- **Auto Parts**: gives every piece of the model its own tone, so touching pieces get different swatches.

### Shading

Each swatch is a strip that runs from a shadow colour, through the base colour, to a light colour. Shading moves faces along that strip.

- **Auto Shade**: lightens faces that face the light and raised edges, and darkens creases.
- **Ramps**: a gradient in a fixed direction, between two points you drag, or along a line you draw.
- **Shadow and Light sliders**: set how dark and how bright the ends of every swatch are.
- **Custom Gradient**: choose the shadow and light colours of one swatch by hand.

### Colour variants

Keep several colourings of the same model in one atlas, such as a red team and a blue team, and switch between them with a click.

### Export

- **Export Textures**: PNG maps with presets for Unity, Unreal and a generic set of separate maps. One set per colour variant if you want it.
- **Save and Load Palette**: store a palette as a JSON file and reuse it on another model.
- **Find Errors**: selects faces whose UVs have slipped off their swatch.

## Status

Atlas Hero is in active development and the version number is below 1.0, so expect changes. Files made with earlier versions are kept working.

Bug reports and ideas are welcome on the [issues page](https://github.com/KeelanJon/atlas-hero/issues).

## Development

The add-on is the `atlas_hero` folder. To build the zip:

```
blender --command extension build --source-dir atlas_hero --output-dir dist
```

To run the tests:

```
blender --background --factory-startup --python tests/test_headless.py
```

## Licence

GPL-3.0-or-later. See [LICENSE](LICENSE).
