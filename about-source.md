# About 3DRBX-MT

*The Next-Gen 3D Roblox Model Migration Tool*

Website: getrbx3d.qzz.io · Source code: github.com/SharkyA7/3DRBX-MT

## Welcome

3DRBX-MT downloads Roblox assets and converts them into formats you can use in other software. It supports player avatars, catalog items and accessories, audio from Roblox Creator, 2D images (profile wallpapers and textures), videos, fonts and 3D model assets. It works on mobile, tablet, laptop and PC.

Exported files can be imported into Roblox Studio, Blender, Unreal Engine, Unity, Prisma 3D, Nomad Sculpt and PolyX3D.

## Privacy & Security

- 3DRBX-MT never asks for your personal data and never forces you to log in.
- Logging in with Roblox is optional. It uses the official Roblox OAuth and is only used to give you higher request limits and to save Catalog Codes.
- Your Roblox password and credentials stay on Roblox's servers. 3DRBX-MT never sees or stores them, and never stores users' Roblox cookies.
- If you log in, 3DRBX-MT keeps only what its features need, such as your public Roblox user ID and the Catalog Codes you save. Nothing is being stored.
- The server only shows public information about what you download, such as asset IDs, item names and avatar info.
- The site is protected by Cloudflare SSL/TLS encryption and 3DRBX-MT's own security layers.

## Terms of Use

- 3DRBX-MT is open source under the MIT License. You may view, use and modify the code, as long as you keep the copyright notice.
- Do not use this code or repository to steal Roblox accounts or harm other users.
- Please do not change the Python backend unless you understand what you are changing.
- Downloaded assets belong to Roblox and the original creators. Do not re-upload, resell or claim other people's work as your own.
- I am not responsible for explicit or inappropriate characters or assets that users choose to download. Use this tool at your own risk.
- 3DRBX-MT is an unofficial tool. It is not affiliated with or endorsed by Roblox Corporation.

## What the Name Means

**3DRBX** comes from "3D" and "Roblox". The tool downloads Roblox assets and turns them into 3D models you can download.

**3DRBX-M** stands for **.RBXM, Model and Migration**. The tool supports .RBXM files (in the 3D Assets feature, which is still in beta, and complex files may not convert) and migrates your Roblox 3D models to your devices as .OBJ, GLTF/GLB and FBX files.

**3DRBX-MT** adds **T for Tools**. The site is an all-in-one toolbox, including a Texture Generator that edits textures and creates Albedo, Metallic, Emissive, Roughness and other maps. It also includes a texture upscaler that runs locally on your device and uses mathematics instead of AI, so textures never turn into unrecognizable AI guesses.

## Features

### 1. Avatar

Download any player's avatar by typing their username (for example Player\_bacon) or their user ID. After fetching, choose a file type: OBJ or GLTF/GLB. Processing is optimized, so it should be quick.

### 2. Catalog

Download any item from the Roblox Marketplace, such as accessories, hats and shirts. You can search the catalog directly on the site, without leaving to search on roblox.com and copy IDs. Click an item and it is fetched automatically.

**Packed Catalog:** search and fetch several items first, then download everything you picked in one go instead of one by one.

**User Catalog:** fetch what a player is wearing and it is added to your Packed Catalog automatically. This only supports OBJ downloads, not GLTF/GLB.

### 3. Catalog Code

Send your Packed Catalog to Catalog Code to save it as a code. Logging in with Roblox is required to save a code. You can keep the code private or make it public so others can use it.

### 4. Audio

Go to create.roblox.com, open Audio, search for a sound and copy its ID. Paste the ID into 3DRBX-MT and download. Audio is saved in Roblox's original .ogg format.

### 5. 3D Assets (Beta, under development)

Download 3D model assets from create.roblox.com as RBXM or GLB.

### 6. 2D Assets

Download 2D images, videos and fonts from create.roblox.com. Paste the ID and choose a download option.

### 7. Flipbook

Create or edit animated textures and sprite sheets for Roblox ParticleEmitters, Beams, UI animations, or script-animated mesh surfaces.

- **Frame arrangement and grid packing:** packs separate image frames into one grid (such as 2x2, 4x4, 8x8, or custom rows and columns) so Roblox can play them one after another as an animation.
- **Editing and playback check:** adjust frame order, spacing or individual frames, and preview the animation loop before exporting the final sprite sheet.

### 8. UV Editor

View, check and adjust how a 2D texture wraps around your 3D model, without opening heavy desktop software.

- **UV map overlay:** shows the model's flattened 2D wireframe (UV islands) on top of your texture, so you can see which part of the image covers each face.
- **Alignment and seam fixing:** move, scale or align texture details to match the UV layout. This prevents misplaced logos, stretched patterns and visible seams before you export the final model and textures.
- **GPU option:** the UV Editor can use your device's GPU through WebGPU.

### 9. Roblox Materials

Quick, free access to official Roblox PBR materials, such as Plastic, Wood, Metal, Concrete, Fabric and Cobblestone. Use them as base textures, overlays or references for your own models.

This connects directly to MaximumADHD's public Roblox-Materials repository on GitHub (github.com/MaximumADHD/Roblox-Materials). You can browse and download clean PNG maps: Color (Albedo), Normal, Metalness, Roughness, Height and TintMask. Combine them with your textures or import them into your 3D software.

### 10. 3D Texture Preview

Test your generated or edited PBR textures on a 3D mesh before downloading or importing them into Roblox Studio, Blender, Prisma 3D or Nomad Sculpt. This saves time if a texture looks stretched, misaligned or badly shaded.

It applies your active texture maps (Albedo, Normal, Metallic, Roughness and Emissive) in real time, so you can rotate and zoom to see how light reacts across the surface.

**Why is Curvature not included?** Roblox's PBR system (SurfaceAppearance and MaterialVariant) has no separate Curvature slot. Curvature is only a 2D helper used to create edge wear, highlights or dirt masks that get baked into your Albedo or Roughness maps.

### 11. Texture Upscaler

The upscaler makes textures larger and sharper locally on your device, using mathematical resampling filters instead of AI. Filters are grouped below.

**A. Lanczos (windowed sinc)**

Lanczos is a mathematical resampling filter. An ideal sinc filter reconstructs images cleanly but extends forever, so Lanczos multiplies it by a window function and cuts it off at a set radius, set by the lobe count (a).

How it works:

1. **Choose a lobe size** (a = 2, 3, 4 or 5). More lobes sample more surrounding pixels and give stronger edges, but take longer and can cause ringing (halos) on high-contrast edges.
2. **Sample neighboring pixels** within the kernel window for each output pixel.
3. **Compute weights** from the Lanczos kernel, which fades smoothly to zero at the window edge.
4. **Sum the weighted pixels** to rebuild a sharper, cleaner output pixel.

Modes:

- **Lanczos2** (2 lobes, faster): smaller radius, quickest and lightest on devices.
- **Lanczos3** (3 lobes, sharp, good for photos): balanced and crisp.
- **Lanczos4** (4 lobes, sharper): stronger edge definition and fine detail.
- **Lanczos5** (5 lobes, maximum sharpness): the widest kernel; needs more processing power and care against ringing.

**B. Mitchell-Netravali (cubic splines)**

A two-parameter (B, C) cubic filter that balances sharpness and smoothness.

- **Hermite** (B=0, C=0): very smooth transitions with no overshoot or ringing.
- **Catmull-Rom** (B=0, C=0.5): sharper; passes through the original pixel values, with crisp edges and slight ringing.
- **Mitchell** (B=1/3, C=1/3): the classic balanced preset, minimizing both blur and ringing.
- **Robidoux** (minimal error, soft): clean and slightly soft, accurate across repeated resizes.
- **RobidouxSharp** (ImageMagick default, balanced): a sharper Robidoux that keeps detail with few artifacts.

**C. B-Spline**

Smooth filters that prefer clean gradients over aggressive sharpening.

- **Spline16** (2 lobes): fast and lightweight.
- **Spline36** (3 lobes): balanced detail and smoothness.
- **Spline64** (4 lobes): high precision, very clean curves and gradients.
- **2xSSAA Spline64** (max quality, 2 passes): supersamples in two passes to remove aliasing for maximum smoothness.

**D. Windowed sinc (other windows)**

Like Lanczos, but with different window curves to control ringing.

- **Hamming** (less ringing): a cosine window that reduces halos.
- **Blackman-Harris** (low ringing): strongly suppresses ringing for very clean edges.
- **Kaiser** (adjustable, alpha=4): balances sharp detail and low ringing.

**E. EWA Jinc (elliptical weighted average)**

Uses a circular sampling area instead of a square grid, so diagonal edges and rotated textures look smoother.

- **EWA Jinc:** ImageMagick's signature circular filter for natural diagonals and curves.
- **EWA Jinc Sharp:** keeps finer surface texture without jagged stair-steps.

**F. GEGL Recursive**

Non-linear resampling from GIMP/GEGL that adapts to local contrast.

- **NoHalo** (no ringing): prevents halos while keeping edges clean.
- **LoHalo** (balanced, slight halo): sharper results with small, controlled halos.

**G. Edge-directed / game upscalers**

Shader-based upscalers that detect edge direction and rebuild crisp shapes.

- **AMD FSR 1.0 EASU:** reads local gradients to rebuild sharp, smooth edges without blur.
- **NVIDIA Image Scaling (NIS):** directional scaling with adaptive sharpening.
- **RAVU KrigBilateral:** edge-aware math that upscales curves and contours cleanly.

**H. Pixel art / pattern matching**

For low-resolution sprites, retro textures and hard-edged graphics.

- **xBRZ** (2x, 3x, 4x): detects pixel patterns to smooth diagonals and corners without blur.
- **ScalePx** (2x, 3x): fast pattern matching that cleanly doubles or triples pixel art.
- **Nearest** (no blur): copies exact pixels for crisp, blocky results.

**I. Post-processing (Pass 2, optional)**

Second-pass filters applied after upscaling.

- **AMD CAS:** boosts contrast in low-contrast details without over-sharpening sharp edges.
- **RCAS:** FSR's refined sharpening pass; limits artifacts and halos.
- **Unsharp Mask:** classic sharpening by subtracting a blurred copy from the original.
- **Bilateral Filter:** removes noise and compression grain while keeping hard edges.
- **Guided Filter:** smooths flat areas using the texture itself as a guide, without blurring boundaries.

## Performance & Hardware (CPU vs GPU)

> **Warning:** upscaling runs on your own device, with no cloud servers. Some filters need a lot of processing power, especially on 2K/4K textures and on mobile devices.

**Heaviest (slowest, highest load)**

- **2xSSAA Spline64:** two full passes at double resolution with a 4-lobe kernel; very demanding on memory and time.
- **EWA Jinc and EWA Jinc Sharp:** sample a 2D circular area per pixel, which multiplies the math.
- **Lanczos5 and Spline64:** wide kernels read a large grid of pixels for every output pixel.
- **NoHalo and LoHalo:** recursive subdivision and local contrast math, slower than standard cubic filters.
- **xBRZ 4x:** heavy pattern matching on large pixel areas.

**GPU-heavy (shader and parallel math)**

- FSR 1.0 EASU, NVIDIA NIS and RAVU KrigBilateral, plus Pass 2 filters (CAS, RCAS, Bilateral, Guided).
- These are built for parallel pixel shaders. They run fast on a GPU, but stacking Pass 1 and Pass 2 on large textures loads GPU memory bandwidth and shader cores.

**CPU-heavy (when running on CPU or software fallback)**

- Multi-lobe filters (Lanczos4, Lanczos5, Spline64), EWA Jinc, GEGL (NoHalo/LoHalo) and xBRZ need heavy per-pixel math.
- If your browser falls back to CPU, expect high CPU use and longer waits.

**Lightweight and fast (recommended for mobile and quick batches)**

- Nearest, Hermite, Catmull-Rom, Mitchell, Spline16 and Lanczos2: fast, with little heat or battery drain.

## "Activate GPU" Option

When enabled, 3DRBX-MT uses WebGPU to offload supported shader, image and texture math to your GPU instead of running everything on CPU threads.

- **Automatic CPU fallback:** if the GPU is unavailable, fails to start, or doesn't support a filter, 3DRBX-MT switches to the CPU so the upscale still finishes.
- **Pros:** faster shader and post-processing filters, and less CPU strain.
- **Caveats:** CPU-bound filters will not get faster with GPU on. GPU mode also uses VRAM or shared memory, so large textures or long multi-pass chains can slow down, run out of memory, or reset the browser on low-RAM devices.
- If the GPU glitches or crashes, turn the option off to use standard processing.

## Source Code, Credits & License

**Source code:** github.com/SharkyA7/3DRBX-MT

**License:** MIT. Keep the copyright notice when you reuse the code.

**Created and maintained by** Shafarois (GitHub: SharkyA7).

### Built with help from

- **Faizdzn** (rblxapi\_backend): Roblox endpoints and backend code that 3DRBX-MT's catalog and avatar downloads are based on.
- **MaximumADHD:** Roblox file-format work and the Roblox-Materials PBR sets, which helped 3DRBX-MT keep supporting RBXM and Roblox assets.
- **Mio3 UV (Mio):** the UV Editor tools are based on this code.
- **TextureWizz:** the idea for the Texture Generator and Flipbook tools. https://texturewiz.com/
- **Roblox Corporation:** all assets belong to Roblox and the original creators.

### Infrastructure & thanks

- **Cloudflare:** SSL/TLS encryption, security protection, CDN speed and Workers edge caching. Thank you for keeping 3DRBX-MT safe and fast.
- **Vercel** (backend hosting), **Supabase** (database) and **GitHub** (code and deployment).
- **WebGPU:** the W3C GPU for the Web Working Group, and the browser teams behind Dawn (Chrome/Edge), wgpu (Firefox) and WebKit (Safari).

### Libraries

three.js (MIT) · JSZip (MIT/GPLv3) · msgpack-javascript (ISC) · Motion (MIT) · Flask, httpx and python-dotenv (BSD) · cloudscraper and supabase (MIT) · requests, bcrypt and msgpack (Apache-2.0) · lz4 (BSD)

### Upscaler algorithms

- Lanczos: Claude Duchon (from Cornelius Lanczos's work)
- Mitchell-Netravali: Don Mitchell and Arun Netravali
- Catmull-Rom: Edwin Catmull and Raphael Rom
- Robidoux, RobidouxSharp, NoHalo and LoHalo: Nicolas Robidoux and others (ImageMagick, GEGL/GIMP)
- EWA Jinc: Paul Heckbert (via ImageMagick)
- Spline16/36/64: Helmut Dersch (Panorama Tools)
- AMD FSR 1.0 (EASU/RCAS) and CAS: AMD (MIT)
- NVIDIA Image Scaling: NVIDIA (MIT)
- RAVU and KrigBilateral: mpv community shaders
- xBRZ: Zenju
- Bilateral filter: Tomasi and Manduchi · Guided filter: Kaiming He

*3DRBX-MT is an unofficial tool and is not affiliated with or endorsed by Roblox Corporation.*
