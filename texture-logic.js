// Texture Map Generator Logic Module
// Shared between index.html and index-redesign.html

// ===== Constants =====
const TEX_MAP_KEYS = {
  albedo: "canvas-albedo", normal: "canvas-normal", roughness: "canvas-roughness", ao: "canvas-ao",
  emissive: "canvas-emissive", curvature: "canvas-curvature", specular: "canvas-specular",
  bump: "canvas-bump", metallic: "canvas-metallic", alpha: "canvas-alpha"
};

const UPSCALE_MAX_LONG_SIDE = 8192;
const UPSCALE_MAX_PIXELS = 67108864; // 64 MP

const TEX_SETTINGS_CONFIG = {
  albedo: {
    sliders: [
      { key: "strength", label: "Strength", min: 0, max: 200, def: 100, unit: "%" },
      { key: "contrast", label: "Contrast", min: -100, max: 100, def: 0, unit: "" },
      { key: "brightness", label: "Brightness", min: -100, max: 100, def: 0, unit: "" },
      { key: "hue", label: "Hue Shift", min: -180, max: 180, def: 0, unit: "°" },
      { key: "saturation", label: "Saturation", min: -100, max: 100, def: 0, unit: "" },
      { key: "colorBrightness", label: "Color Brightness", min: -100, max: 100, def: 0, unit: "" }
    ],
    toggles: [{ key: "seamless", label: "Make Seamless", def: false }]
  },
  normal: {
    sliders: [
      { key: "strength", label: "Intensity", min: 0, max: 200, def: 100, unit: "%" },
      { key: "blur", label: "Blur", min: 0, max: 8, def: 0, unit: "px" },
      { key: "sharpen", label: "Sharpen", min: 0, max: 100, def: 0, unit: "%" },
      { key: "detailScale", label: "Detail Scale", min: 0, max: 200, def: 100, unit: "%" }
    ],
    toggles: [
      { key: "invertX", label: "Invert X (Red)", def: false },
      { key: "invertY", label: "Invert Y (Green)", def: false },
      { key: "seamless", label: "Make Seamless", def: false }
    ]
  },
  roughness: {
    sliders: [
      { key: "strength", label: "Strength", min: 0, max: 200, def: 100, unit: "%" },
      { key: "blur", label: "Blur", min: 0, max: 8, def: 0, unit: "px" },
      { key: "contrast", label: "Contrast", min: -100, max: 100, def: 0, unit: "" },
      { key: "brightness", label: "Brightness", min: -100, max: 100, def: 0, unit: "" }
    ],
    toggles: [{ key: "invert", label: "Invert Roughness", def: false }, { key: "seamless", label: "Make Seamless", def: false }]
  },
  metallic: {
    sliders: [
      { key: "strength", label: "Strength", min: 0, max: 200, def: 100, unit: "%" },
      { key: "blur", label: "Blur", min: 0, max: 8, def: 0, unit: "px" },
      { key: "contrast", label: "Contrast", min: -100, max: 100, def: 0, unit: "" },
      { key: "roughness", label: "Roughness", min: -100, max: 100, def: 0, unit: "" },
      { key: "reflectance", label: "Metallic Reflectance", min: 0, max: 100, def: 50, unit: "%" }
    ],
    toggles: [{ key: "invert", label: "Invert Metallic", def: false }, { key: "seamless", label: "Make Seamless", def: false }]
  },
  ao: {
    sliders: [
      { key: "strength", label: "Strength", min: 0, max: 200, def: 100, unit: "%" },
      { key: "blur", label: "Blur", min: 0, max: 8, def: 0, unit: "px" },
      { key: "contrast", label: "Contrast", min: -100, max: 100, def: 0, unit: "" },
      { key: "brightness", label: "Brightness", min: -100, max: 100, def: 0, unit: "" }
    ],
    toggles: [{ key: "invert", label: "Invert AO", def: false }, { key: "seamless", label: "Make Seamless", def: false }]
  },
  emissive: {
    sliders: [
      { key: "strength", label: "Strength", min: 0, max: 200, def: 100, unit: "%" },
      { key: "blur", label: "Blur", min: 0, max: 8, def: 0, unit: "px" },
      { key: "threshold", label: "Threshold", min: 0, max: 255, def: 200, unit: "" },
      { key: "brightness", label: "Brightness", min: -100, max: 100, def: 0, unit: "" }
    ],
    toggles: [{ key: "colorize", label: "Preserve Color", def: true }, { key: "seamless", label: "Make Seamless", def: false }]
  },
  curvature: {
    sliders: [
      { key: "strength", label: "Strength", min: 0, max: 200, def: 100, unit: "%" },
      { key: "blur", label: "Blur", min: 0, max: 8, def: 0, unit: "px" },
      { key: "contrast", label: "Contrast", min: -100, max: 100, def: 0, unit: "" },
      { key: "brightness", label: "Brightness", min: -100, max: 100, def: 0, unit: "" }
    ],
    toggles: [{ key: "seamless", label: "Make Seamless", def: false }]
  },
  specular: {
    sliders: [
      { key: "strength", label: "Strength", min: 0, max: 200, def: 100, unit: "%" },
      { key: "blur", label: "Blur", min: 0, max: 8, def: 0, unit: "px" },
      { key: "contrast", label: "Contrast", min: -100, max: 100, def: 0, unit: "" },
      { key: "brightness", label: "Brightness", min: -100, max: 100, def: 0, unit: "" }
    ],
    toggles: [{ key: "seamless", label: "Make Seamless", def: false }]
  },
  bump: {
    sliders: [
      { key: "strength", label: "Strength", min: 0, max: 200, def: 100, unit: "%" },
      { key: "blur", label: "Blur", min: 0, max: 8, def: 0, unit: "px" },
      { key: "contrast", label: "Contrast", min: -100, max: 100, def: 0, unit: "" },
      { key: "threshold", label: "Threshold", min: 0, max: 255, def: 128, unit: "" }
    ],
    toggles: [{ key: "seamless", label: "Make Seamless", def: false }]
  },
  alpha: {
    sliders: [
      { key: "strength", label: "Strength", min: 0, max: 200, def: 100, unit: "%" },
      { key: "blur", label: "Blur", min: 0, max: 8, def: 0, unit: "px" },
      { key: "threshold", label: "Threshold", min: 0, max: 255, def: 128, unit: "" }
    ],
    toggles: [{ key: "invert", label: "Invert Alpha", def: false }, { key: "seamless", label: "Make Seamless", def: false }]
  }
};

// ===== State =====
let texCanvas = null;
let texBaseData = {};
let texCurrentSettings = {};
let texOriginalMaps = {}; // Store original generated maps (never modified) for upscaling
let texActiveMap = "albedo";
let texSettingsOpen = false;
let texApplyTimer = null;
let texOriginalName = "texture";
let texOriginalImg = null;
let texOriginalUrl = null;
let pendingTexImg = null;
let pendingTexUrl = null;
let texwarnActiveFor = null;

let resamplerWorkers = [];
const WORKER_COUNT = 4;
let resamplerCancelToken = { cancelled: false };
let workerQueue = [];
let activeWorkers = 0;
let activeTasks = new Map();
let currentUpscaleController = null;
let gpuUpscaler = null;
let rgbaPackedCanvas = null;
let bakedCanvases = null;

// ===== Utility Functions =====
function formatBytes(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
}

function clampByte(v) { return Math.max(0, Math.min(255, v)); }
function clamp01(v) { return Math.max(0, Math.min(1, v)); }

function hexToRgb(hex) {
  const m = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex);
  return m ? [parseInt(m[1], 16), parseInt(m[2], 16), parseInt(m[3], 16)] : [255, 255, 255];
}

function rgbToHsl(r, g, b) {
  r /= 255; g /= 255; b /= 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b);
  let h, s, l = (max + min) / 2;
  if (max === min) { h = s = 0; }
  else {
    const d = max - min;
    s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
    if (max === r) h = (g - b) / d + (g < b ? 6 : 0);
    else if (max === g) h = (b - r) / d + 2;
    else h = (r - g) / d + 4;
    h /= 6;
  }
  return [h, s, l];
}

function hslToRgb(h, s, l) {
  let r, g, b;
  if (s === 0) { r = g = b = l; }
  else {
    const hue2rgb = function(p, q, t) {
      if (t < 0) t += 1; if (t > 1) t -= 1;
      if (t < 1/6) return p + (q - p) * 6 * t;
      if (t < 1/2) return q;
      if (t < 2/3) return p + (q - p) * (2/3 - t) * 6;
      return p;
    };
    const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
    const p = 2 * l - q;
    r = hue2rgb(p, q, h + 1/3); g = hue2rgb(p, q, h); b = hue2rgb(p, q, h - 1/3);
  }
  return [Math.round(r * 255), Math.round(g * 255), Math.round(b * 255)];
}

function boxBlurImageData(imgData, radius) {
  radius = Math.min(Math.round(radius), 8);
  if (radius <= 0) return imgData;
  const w = imgData.width, h = imgData.height;
  const data = imgData.data;
  const tmp = new Float32Array(data.length);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let r = 0, g = 0, b = 0, a = 0, c = 0;
      for (let k = -radius; k <= radius; k++) {
        const sx = Math.min(w - 1, Math.max(0, x + k));
        const si = (y * w + sx) * 4;
        r += data[si]; g += data[si + 1]; b += data[si + 2]; a += data[si + 3]; c++;
      }
      const di = (y * w + x) * 4;
      tmp[di] = r / c; tmp[di + 1] = g / c; tmp[di + 2] = b / c; tmp[di + 3] = a / c;
    }
  }
  const out = new Uint8ClampedArray(data.length);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let r = 0, g = 0, b = 0, a = 0, c = 0;
      for (let k = -radius; k <= radius; k++) {
        const sy = Math.min(h - 1, Math.max(0, y + k));
        const si = (sy * w + x) * 4;
        r += tmp[si]; g += tmp[si + 1]; b += tmp[si + 2]; a += tmp[si + 3]; c++;
      }
      const di = (y * w + x) * 4;
      out[di] = r / c; out[di + 1] = g / c; out[di + 2] = b / c; out[di + 3] = a / c;
    }
  }
  return new ImageData(out, w, h);
}

function sharpenImageData(imgData, amount) {
  const w = imgData.width, h = imgData.height;
  const src = imgData.data;
  const out = new Uint8ClampedArray(src.length);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * 4;
      for (let ch = 0; ch < 3; ch++) {
        const c = src[i + ch];
        const l = src[(y * w + Math.max(0, x - 1)) * 4 + ch];
        const r = src[(y * w + Math.min(w - 1, x + 1)) * 4 + ch];
        const u = src[(Math.max(0, y - 1) * w + x) * 4 + ch];
        const dn = src[(Math.min(h - 1, y + 1) * w + x) * 4 + ch];
        const edge = c * 4 - l - r - u - dn;
        out[i + ch] = clampByte(c + edge * amount * 0.5);
      }
      out[i + 3] = src[i + 3];
    }
  }
  return new ImageData(out, w, h);
}

function makeSeamlessImageData(imgData) {
  const w = imgData.width, h = imgData.height;
  const src = imgData.data;
  const halfW = Math.floor(w / 2), halfH = Math.floor(h / 2);
  const shifted = new Uint8ClampedArray(src.length);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const sx = (x + halfW) % w, sy = (y + halfH) % h;
      const si = (sy * w + sx) * 4, di = (y * w + x) * 4;
      shifted[di] = src[si]; shifted[di + 1] = src[si + 1]; shifted[di + 2] = src[si + 2]; shifted[di + 3] = src[si + 3];
    }
  }
  const out = new Uint8ClampedArray(src.length);
  const blendW = Math.max(6, Math.floor(w * 0.12));
  const blendH = Math.max(6, Math.floor(h * 0.12));
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * 4;
      const dx = Math.min(Math.abs(x - halfW), w - Math.abs(x - halfW));
      const dy = Math.min(Math.abs(y - halfH), h - Math.abs(y - halfH));
      let mask = 0;
      if (dx < blendW) mask = Math.max(mask, 1 - dx / blendW);
      if (dy < blendH) mask = Math.max(mask, 1 - dy / blendH);
      for (let ch = 0; ch < 4; ch++) {
        out[i + ch] = src[i + ch] * (1 - mask) + shifted[i + ch] * mask;
      }
    }
  }
  return new ImageData(out, w, h);
}

// ===== Texture Settings =====
function initTexSettings(key) {
  const cfg = TEX_SETTINGS_CONFIG[key];
  const s = {};
  cfg.sliders.forEach(function(sl) { s[sl.key] = sl.def; });
  cfg.toggles.forEach(function(tg) { s[tg.key] = tg.def; });
  if (cfg.color) { s[cfg.color.key] = cfg.color.def; s[cfg.color.toggleKey] = false; }
  texCurrentSettings[key] = s;
}

function scheduleTexApply(key) {
  clearTimeout(texApplyTimer);
  texApplyTimer = setTimeout(function() { applyTexAdjustments(key); }, 60);
}

function resetTexSettings(key) {
  initTexSettings(key);
  applyTexAdjustments(key);
}

function applyTexAdjustments(key) {
  const base = texBaseData[key];
  if (!base) return;
  const s = texCurrentSettings[key];
  if (!s) return;
  const w = base.width, h = base.height;
  const data = base.data;
  let out = new ImageData(new Uint8ClampedArray(data), w, h);

  // Sliders
  if (s.strength !== undefined && s.strength !== 100) {
    const mult = s.strength / 100;
    const d = out.data;
    for (let i = 0; i < d.length; i += 4) {
      d[i] = clampByte(d[i] * mult);
      d[i + 1] = clampByte(d[i + 1] * mult);
      d[i + 2] = clampByte(d[i + 2] * mult);
    }
  }
  if (s.contrast !== undefined && s.contrast !== 0) {
    const factor = (259 * (s.contrast + 255)) / (255 * (259 - s.contrast));
    const d = out.data;
    for (let i = 0; i < d.length; i += 4) {
      for (let ch = 0; ch < 3; ch++) {
        d[i + ch] = clampByte(factor * (d[i + ch] - 128) + 128);
      }
    }
  }
  if (s.brightness !== undefined && s.brightness !== 0) {
    const d = out.data;
    for (let i = 0; i < d.length; i += 4) {
      for (let ch = 0; ch < 3; ch++) {
        d[i + ch] = clampByte(d[i + ch] + s.brightness);
      }
    }
  }
  if (s.hue !== undefined && s.hue !== 0) {
    const d = out.data;
    const shift = s.hue / 360;
    for (let i = 0; i < d.length; i += 4) {
      const [h, s2, l] = rgbToHsl(d[i], d[i + 1], d[i + 2]);
      const [nr, ng, nb] = hslToRgb((h + shift) % 1, s2, l);
      d[i] = nr; d[i + 1] = ng; d[i + 2] = nb;
    }
  }
  if (s.saturation !== undefined && s.saturation !== 0) {
    const d = out.data;
    const mult = 1 + s.saturation / 100;
    for (let i = 0; i < d.length; i += 4) {
      const [h, s2, l] = rgbToHsl(d[i], d[i + 1], d[i + 2]);
      const [nr, ng, nb] = hslToRgb(h, clamp01(s2 * mult), l);
      d[i] = nr; d[i + 1] = ng; d[i + 2] = nb;
    }
  }
  if (s.colorBrightness !== undefined && s.colorBrightness !== 0) {
    const d = out.data;
    for (let i = 0; i < d.length; i += 4) {
      for (let ch = 0; ch < 3; ch++) {
        d[i + ch] = clampByte(d[i + ch] + s.colorBrightness);
      }
    }
  }
  if (s.blur !== undefined && s.blur > 0) out = boxBlurImageData(out, s.blur);
  if (s.sharpen !== undefined && s.sharpen > 0) out = sharpenImageData(out, s.sharpen / 100);
  if (s.invert !== undefined && s.invert) {
    const d = out.data;
    for (let i = 0; i < d.length; i += 4) {
      for (let ch = 0; ch < 3; ch++) d[i + ch] = 255 - d[i + ch];
    }
  }
  if (s.invertX !== undefined && s.invertX) {
    const d = out.data;
    for (let i = 0; i < d.length; i += 4) d[i] = 255 - d[i];
  }
  if (s.invertY !== undefined && s.invertY) {
    const d = out.data;
    for (let i = 0; i < d.length; i += 4) d[i + 1] = 255 - d[i + 1];
  }
  if (s.threshold !== undefined && s.threshold >= 0) {
    const d = out.data;
    for (let i = 0; i < d.length; i += 4) {
      const g = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
      const v = g > s.threshold ? 255 : 0;
      d[i] = d[i + 1] = d[i + 2] = v;
    }
  }
  if (s.colorize !== undefined && !s.colorize) {
    // Convert to grayscale
    const d = out.data;
    for (let i = 0; i < d.length; i += 4) {
      const g = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
      d[i] = d[i + 1] = d[i + 2] = g;
    }
  }
  if (s.roughness !== undefined && s.roughness !== 0) {
    // Not implemented yet
  }
  if (s.reflectance !== undefined && s.reflectance !== 50) {
    // Not implemented yet
  }
  if (s.detailScale !== undefined && s.detailScale !== 100) {
    // Not implemented yet
  }
  if (s.seamless !== undefined && s.seamless) out = makeSeamlessImageData(out);

  // Write back to canvas
  const canvas = document.getElementById(TEX_MAP_KEYS[key]);
  if (canvas) {
    canvas.getContext('2d').putImageData(out, 0, 0);
  }
}

// ===== Canvas Helpers =====
function drawToCanvas(id, src) {
  const c = document.getElementById(id);
  if (!c) { console.log('[drawToCanvas] Canvas not found:', id); return; }
  console.log('[drawToCanvas]', id, '←', src.width, 'x', src.height);
  c.width = src.width; c.height = src.height;
  c.getContext("2d").drawImage(src, 0, 0);
}

function putImageData(id, imgData, w, h) {
  const c = document.getElementById(id);
  if (!c) return;
  c.width = w; c.height = h;
  c.getContext("2d").putImageData(imgData, 0, 0);
}

// ===== Map Generation =====
function generateMaps(src, mode) {
  const w = src.width, h = src.height;
  const ctx = src.getContext("2d");
  const data = ctx.getImageData(0, 0, w, h).data;

  console.log('[generateMaps] src:', w, 'x', h, '| mode:', mode, '| first pixel:', data.slice(0, 4));

  const generateAll = mode === 'all';
  const generatePBR = mode === 'pbr' || generateAll;
  const generateBasic = mode === 'basic' || generatePBR || generateAll;

  function gray(i) { return 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2]; }

  // Albedo (always generated as base)
  console.log('[generateMaps] Drawing albedo to canvas-albedo');
  drawToCanvas("canvas-albedo", src);
  const albedoCanvas = document.getElementById("canvas-albedo");
  if (albedoCanvas) {
    const albedoData = albedoCanvas.getContext("2d").getImageData(0, 0, albedoCanvas.width, albedoCanvas.height).data;
    const nonZero = albedoData.filter(v => v !== 0).length;
    console.log('[generateMaps] Albedo canvas:', albedoCanvas.width, 'x', albedoCanvas.height, '| non-zero:', nonZero, '/', albedoData.length);
  }

  // Normal map
  if (generateBasic) {
    const nrm = new ImageData(w, h);
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const l = gray(((y * w + Math.max(x - 1, 0)) * 4));
        const r = gray(((y * w + Math.min(x + 1, w - 1)) * 4));
        const u = gray(((Math.max(y - 1, 0) * w + x) * 4));
        const d = gray(((Math.min(y + 1, h - 1) * w + x) * 4));
        const nx = ((l - r) / 255) * 0.5 + 0.5;
        const ny = ((u - d) / 255) * 0.5 + 0.5;
        const i = (y * w + x) * 4;
        nrm.data[i] = nx * 255; nrm.data[i + 1] = ny * 255; nrm.data[i + 2] = 255; nrm.data[i + 3] = 255;
      }
    }
    putImageData("canvas-normal", nrm, w, h);
  }

  // Roughness map (inverted grayscale)
  if (generateBasic) {
    const rgh = new ImageData(w, h);
    for (let i = 0; i < data.length; i += 4) {
      const g = 255 - gray(i);
      rgh.data[i] = rgh.data[i + 1] = rgh.data[i + 2] = g; rgh.data[i + 3] = 255;
    }
    putImageData("canvas-roughness", rgh, w, h);
  }

  // AO map (darkened edges)
  if (generatePBR) {
    const ao = new ImageData(w, h);
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const i = (y * w + x) * 4;
        const c = gray(i);
        const edge = Math.abs(c - (y > 0 ? gray(((y - 1) * w + x) * 4) : c)) + Math.abs(c - (x > 0 ? gray((y * w + x - 1) * 4) : c));
        const ao_val = Math.max(0, c - edge * 2);
        ao.data[i] = ao.data[i + 1] = ao.data[i + 2] = ao_val; ao.data[i + 3] = 255;
      }
    }
    putImageData("canvas-ao", ao, w, h);
  }

  // Emissive map (bright areas - preserves original RGB color)
  if (generateAll) {
    const emi = new ImageData(w, h);
    for (let i = 0; i < data.length; i += 4) {
      const g = gray(i);
      if (g > 200) {
        emi.data[i] = data[i]; emi.data[i + 1] = data[i + 1]; emi.data[i + 2] = data[i + 2];
      } else {
        emi.data[i] = emi.data[i + 1] = emi.data[i + 2] = 0;
      }
      emi.data[i + 3] = 255;
    }
    putImageData("canvas-emissive", emi, w, h);
  }

  // Curvature map (edge detection)
  if (generateAll) {
    const curv = new ImageData(w, h);
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const i = (y * w + x) * 4;
        const c = gray(i);
        const r = gray((y * w + Math.min(x + 1, w - 1)) * 4);
        const d = gray((Math.min(y + 1, h - 1) * w + x) * 4);
        const edge = Math.min(255, Math.abs(c - r) * 3 + Math.abs(c - d) * 3);
        curv.data[i] = curv.data[i + 1] = curv.data[i + 2] = edge; curv.data[i + 3] = 255;
      }
    }
    putImageData("canvas-curvature", curv, w, h);
  }

  // Specular map (mid-range values)
  if (generateAll) {
    const spec = new ImageData(w, h);
    for (let i = 0; i < data.length; i += 4) {
      const g = gray(i);
      const v = Math.min(255, g * 1.2);
      spec.data[i] = spec.data[i + 1] = spec.data[i + 2] = v; spec.data[i + 3] = 255;
    }
    putImageData("canvas-specular", spec, w, h);
  }

  // Bump map (similar to height, high contrast grayscale)
  if (generateAll) {
    const bump = new ImageData(w, h);
    for (let i = 0; i < data.length; i += 4) {
      const g = gray(i);
      const v = g > 128 ? 255 : 0;
      bump.data[i] = bump.data[i + 1] = bump.data[i + 2] = v; bump.data[i + 3] = 255;
    }
    putImageData("canvas-bump", bump, w, h);
  }

  // Metallic map (very bright or very dark areas)
  if (generatePBR) {
    const metal = new ImageData(w, h);
    for (let i = 0; i < data.length; i += 4) {
      const g = gray(i);
      const v = g > 180 ? 255 : g < 50 ? 100 : 0;
      metal.data[i] = metal.data[i + 1] = metal.data[i + 2] = v; metal.data[i + 3] = 255;
    }
    putImageData("canvas-metallic", metal, w, h);
  }

  // Alpha map (luminance-threshold mask)
  if (generateAll) {
    const alp = new ImageData(w, h);
    for (let i = 0; i < data.length; i += 4) {
      const g = gray(i);
      const v = g > 128 ? 255 : 0;
      alp.data[i] = alp.data[i + 1] = alp.data[i + 2] = v; alp.data[i + 3] = 255;
    }
    putImageData("canvas-alpha", alp, w, h);
  }

  // Clear canvases for maps not generated (so they don't show stale data)
  const allMapIds = ['canvas-albedo', 'canvas-normal', 'canvas-roughness', 'canvas-ao', 'canvas-emissive', 'canvas-curvature', 'canvas-specular', 'canvas-bump', 'canvas-metallic', 'canvas-alpha'];
  const generatedMapIds = ['canvas-albedo'];
  if (generateBasic) generatedMapIds.push('canvas-normal', 'canvas-roughness');
  if (generatePBR) generatedMapIds.push('canvas-ao', 'canvas-metallic');
  if (generateAll) generatedMapIds.push('canvas-emissive', 'canvas-curvature', 'canvas-specular', 'canvas-bump', 'canvas-alpha');

  allMapIds.forEach(id => {
    if (!generatedMapIds.includes(id)) {
      const canvas = document.getElementById(id);
      if (canvas) {
        const ctx = canvas.getContext('2d');
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        canvas.width = 1;
        canvas.height = 1;
      }
    }
  });

  // Capture pristine base data + reset settings for every GENERATED map so sliders are non-destructive
  generatedMapIds.forEach(id => {
    const key = id.replace('canvas-', '');
    const cv = document.getElementById(id);
    if (cv) {
      const imageData = cv.getContext("2d").getImageData(0, 0, cv.width, cv.height);
      texBaseData[key] = imageData;
      // Store original maps for upscaling (never modified)
      texOriginalMaps[key] = {
        width: cv.width,
        height: cv.height,
        data: new Uint8ClampedArray(imageData.data) // Copy the data
      };
      initTexSettings(key);
    }
  });

  selectTexPreview(null, 'canvas-albedo', 'ALBEDO');
}

// ===== Preview Selection =====
function selectTexPreview(e, id, label) {
  const src = document.getElementById(id);
  if (!src) return;

  // Update hero preview - support both original IDs and index-redesign.html IDs
  const hero = document.getElementById('canvas-hero-preview') || document.getElementById('upscale-canvas');
  if (hero) {
    hero.width = src.width;
    hero.height = src.height;
    hero.getContext('2d').drawImage(src, 0, 0);
    hero.style.display = 'block';
    const placeholder = document.getElementById('tex-hero-placeholder') || document.getElementById('upscale-placeholder');
    if (placeholder) placeholder.style.display = 'none';
    const heroLabel = document.getElementById('tex-hero-label') || document.getElementById('upscale-preview-badge');
    if (heroLabel) {
      heroLabel.textContent = label;
      heroLabel.style.display = 'block';
    }
  }

  // Update card selection
  document.querySelectorAll('.tex-map-card').forEach(c => c.classList.remove('selected'));
  for (const k in TEX_MAP_KEYS) {
    if (TEX_MAP_KEYS[k] === id) {
      const card = document.querySelector('.tex-map-card[data-map-key="' + k + '"]');
      if (card) card.classList.add('selected');
      texActiveMap = k;
      break;
    }
  }

  if (texSettingsOpen) renderTexSettingsPanel(texActiveMap);
}

function selectTexPreviewNew(e, id, label, key) {
  const src = document.getElementById(id);
  if (!src) return;

  // Show hero section (original ID)
  const heroSection = document.getElementById('tex-section-hero');
  if (heroSection) heroSection.style.display = 'block';

  // Update hero preview - support both original IDs and index-redesign.html IDs
  const hero = document.getElementById('canvas-hero-preview') || document.getElementById('upscale-canvas');
  if (hero) {
    hero.width = src.width;
    hero.height = src.height;
    hero.getContext('2d').drawImage(src, 0, 0);
    hero.style.display = 'block';
    const placeholder = document.getElementById('tex-hero-placeholder') || document.getElementById('upscale-placeholder');
    if (placeholder) placeholder.style.display = 'none';
    const heroLabel = document.getElementById('tex-hero-label') || document.getElementById('upscale-preview-badge');
    if (heroLabel) {
      heroLabel.textContent = label;
      heroLabel.style.display = 'block';
    }
  }

  // Update card selection
  document.querySelectorAll('.tex-map-card').forEach(c => c.classList.remove('selected'));
  const card = document.querySelector('.tex-map-card[data-map-key="' + key + '"]');
  if (card) card.classList.add('selected');

  // Update active map for settings
  for (const k in TEX_MAP_KEYS) {
    if (TEX_MAP_KEYS[k] === id) {
      texActiveMap = k;
      break;
    }
  }

  if (texSettingsOpen) renderTexSettingsPanel(texActiveMap);
}

// ===== Settings Panel =====
function renderTexSettingsPanel(key) {
  const cfg = TEX_SETTINGS_CONFIG[key];
  if (!cfg || !texCurrentSettings[key]) return;
  const s = texCurrentSettings[key];
  const panel = document.getElementById("tex-settings-panel");
  if (!panel) return;
  let html = "";
  cfg.sliders.forEach(function(sl) {
    html += '<div class="tex-set-row">'
      + '<div class="tex-set-label"><b>' + sl.label + '</b><span class="tex-set-val" id="tex-val-' + key + '-' + sl.key + '">' + s[sl.key] + sl.unit + '</span></div>'
      + '<input type="range" min="' + sl.min + '" max="' + sl.max + '" value="' + s[sl.key] + '" oninput="updateTexSetting(\'' + key + '\',\'' + sl.key + '\',this.value,\'' + sl.unit + '\')">'
      + '</div>';
  });
  if (cfg.color) {
    html += '<div class="tex-set-toggle"><b>' + cfg.color.toggleLabel + '</b>'
      + '<label class="tex-switch"><input type="checkbox" ' + (s[cfg.color.toggleKey] ? 'checked' : '') + ' onchange="updateTexToggle(\'' + key + '\',\'' + cfg.color.toggleKey + '\',this.checked)"><span class="tex-switch-slider"></span></label></div>'
      + '<div class="tex-set-color-row"><input type="color" value="' + s[cfg.color.key] + '" onchange="updateTexColor(\'' + key + '\',\'' + cfg.color.key + '\',this.value)">'
      + '<span style="font-family:var(--font-ui);font-size:10px;color:var(--muted)">' + cfg.color.label + '</span></div>';
  }
  cfg.toggles.forEach(function(tg) {
    html += '<div class="tex-set-toggle"><b>' + tg.label + '</b>'
      + '<label class="tex-switch"><input type="checkbox" ' + (s[tg.key] ? 'checked' : '') + ' onchange="updateTexToggle(\'' + key + '\',\'' + tg.key + '\',this.checked)"><span class="tex-switch-slider"></span></label></div>';
  });
  html += '<button class="tex-set-reset" onclick="resetTexSettings(\'' + key + '\')">↺ RESET TO DEFAULT</button>';
  panel.innerHTML = html;
}

function updateTexSetting(key, slKey, val, unit) {
  texCurrentSettings[key][slKey] = Number(val);
  const el = document.getElementById("tex-val-" + key + "-" + slKey);
  if (el) el.textContent = val + unit;
  scheduleTexApply(key);
}
function updateTexToggle(key, tgKey, val) {
  texCurrentSettings[key][tgKey] = val;
  scheduleTexApply(key);
}
function updateTexColor(key, colorKey, val) {
  texCurrentSettings[key][colorKey] = val;
  scheduleTexApply(key);
}

function toggleTexSettings() {
  texSettingsOpen = !texSettingsOpen;
  const panel = document.getElementById("tex-settings-panel");
  const btn = document.getElementById("tex-gear-btn");
  if (!panel || !btn) return;
  panel.classList.toggle("open", texSettingsOpen);
  btn.classList.toggle("active", texSettingsOpen);
  if (texSettingsOpen) renderTexSettingsPanel(texActiveMap);
}

// ===== Texture Upload & State =====
function updateTexSourcePreview(img, file) {
  // Support both original IDs and index-redesign.html IDs
  const placeholder = document.getElementById('tex-source-placeholder') || document.getElementById('source-placeholder');
  const canvas = document.getElementById('tex-source-canvas') || document.getElementById('source-canvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');

  canvas.width = img.width;
  canvas.height = img.height;
  ctx.drawImage(img, 0, 0);

  if (placeholder) placeholder.style.display = 'none';
  canvas.style.display = 'block';

  const dimsEl = document.getElementById('tex-source-dims') || document.getElementById('src-dim');
  const sizeEl = document.getElementById('tex-source-size') || document.getElementById('src-size');
  const formatEl = document.getElementById('tex-source-format') || document.getElementById('src-type');
  if (dimsEl) dimsEl.textContent = img.width + ' × ' + img.height;
  if (sizeEl) sizeEl.textContent = formatBytes(file.size);
  if (formatEl) formatEl.textContent = file.type || 'Unknown';

  // Update upload zone
  const zone = document.getElementById('tex-upload-zone') || document.getElementById('upload-zone');
  const info = document.getElementById('tex-file-info') || document.getElementById('file-info');
  const nameEl = document.getElementById('tex-file-name') || document.getElementById('file-name');
  const sizeEl2 = document.getElementById('tex-file-size') || document.getElementById('file-size');

  if (zone) zone.classList.add('has-file');
  if (info) info.style.display = 'flex';
  if (nameEl) nameEl.textContent = file.name;
  if (sizeEl2) sizeEl2.textContent = formatBytes(file.size);

  // Enable generate button - support both IDs
  const genBtn = document.getElementById('tex-btn-generate') || document.getElementById('btn-generate');
  if (genBtn) genBtn.disabled = false;
}

function resetTextureState() {
  // Clear working canvases
  texCanvas = null;
  window.texCanvas = null;
  window.texOriginalImg = null;
  window.texOriginalUrl = null;
  window.texOriginalName = null;
  texBaseData = {};
  texCurrentSettings = {};
  texOriginalMaps = {};

  // Clear map canvases (albedo, normal, roughness, etc.) to prevent stale data showing in upscaler
  const mapCanvasIds = ['canvas-albedo', 'canvas-normal', 'canvas-roughness', 'canvas-ao', 'canvas-emissive', 'canvas-curvature', 'canvas-specular', 'canvas-bump', 'canvas-metallic', 'canvas-alpha'];
  mapCanvasIds.forEach(id => {
    const canvas = document.getElementById(id);
    if (canvas) {
      const ctx = canvas.getContext('2d');
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      canvas.width = 1;
      canvas.height = 1;
      canvas.style.display = 'none';
    }
  });

  // Hide map grid, download, upscale sections - support both ID sets
  const sectionIds = [
    'tex-section-maps', 'section-maps',
    'tex-section-download', 'section-download',
    'tex-section-upscale', 'section-upscale',
    'tex-section-hero'
  ];
  sectionIds.forEach(id => {
    const el = document.getElementById(id);
    if (el) el.style.display = 'none';
  });

  // Hide bake sections
  ['tex-bake-prisma', 'tex-bake-blender', 'tex-bake-studio', 'tex-bake-unreal'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.style.display = 'none';
  });

  // Reset upload zone
  const zone = document.getElementById('tex-upload-zone') || document.getElementById('upload-zone');
  const info = document.getElementById('tex-file-info') || document.getElementById('file-info');
  if (zone) zone.classList.remove('has-file');
  if (info) info.style.display = 'none';

  // Reset source preview - support both ID sets
  const placeholder = document.getElementById('tex-source-placeholder') || document.getElementById('source-placeholder');
  const canvas = document.getElementById('tex-source-canvas') || document.getElementById('source-canvas');
  if (placeholder) placeholder.style.display = 'flex';
  if (canvas) { canvas.style.display = 'none'; canvas.width = 1; canvas.height = 1; }
  const dimsEl = document.getElementById('tex-source-dims') || document.getElementById('src-dim');
  const sizeEl = document.getElementById('tex-source-size') || document.getElementById('src-size');
  const formatEl = document.getElementById('tex-source-format') || document.getElementById('src-type');
  if (dimsEl) dimsEl.textContent = '—';
  if (sizeEl) sizeEl.textContent = '—';
  if (formatEl) formatEl.textContent = '—';

  // Reset hero preview - support both ID sets
  const hero = document.getElementById('canvas-hero-preview') || document.getElementById('upscale-canvas');
  if (hero) { hero.style.display = 'none'; hero.width = 1; hero.height = 1; }
  const heroPlaceholder = document.getElementById('tex-hero-placeholder') || document.getElementById('upscale-placeholder');
  if (heroPlaceholder) heroPlaceholder.style.display = 'flex';
  const heroLabel = document.getElementById('tex-hero-label') || document.getElementById('upscale-preview-badge');
  if (heroLabel) { heroLabel.textContent = ''; heroLabel.style.display = 'none'; }

  // Reset upscale UI - support both ID sets
  const upscaleSimpleEl = document.getElementById('tex-upscale-simple') || document.getElementById('upscale-simple');
  const upscaleAutoEl = document.getElementById('tex-upscale-auto') || document.getElementById('upscale-auto');
  if (upscaleSimpleEl && (!upscaleAutoEl || !upscaleAutoEl.checked)) {
    upscaleSimpleEl.value = 'off';
  }

  // Clear status - support both ID sets
  const st = document.getElementById('tex-status') || document.getElementById('main-status-text');
  if (st) st.textContent = '';
  const mainStatus = document.getElementById('tex-main-status') || document.getElementById('main-status');
  if (mainStatus) mainStatus.style.display = 'none';
}

// ===== Status =====
function setTexStatus(text, type) {
  // Support both original IDs and index-redesign.html IDs
  const bar = document.getElementById('tex-main-status') || document.getElementById('main-status');
  const textEl = document.getElementById('tex-main-status-text') || document.getElementById('main-status-text');
  const hiddenEl = document.getElementById('tex-status'); // mirror for old code
  if (textEl) {
    textEl.textContent = text;
    textEl.className = 'tex-status-text ' + (type || '');
    if (type === 'loading') {
      textEl.innerHTML = '<div class="tex-spinner" style="width:14px;height:14px;border:2px solid var(--border);border-top-color:var(--accent);border-radius:50%;animation:spin 1s linear infinite;display:inline-block;margin-right:8px;vertical-align:middle"></div>' + text;
    }
  }
  if (bar) bar.style.display = 'flex';
  if (hiddenEl) hiddenEl.textContent = text;
}

// ===== Upscale Size Computation =====
function computeUpscaleSize(srcW, srcH, opts) {
  const {
    mode = 'factor',
    value = 2,
    appliesTo = 'long',
    customW = srcW,
    customH = srcH,
    lockAspect = true,
    onlyUpscale = true,
    snap = 'none'
  } = opts || {};

  let targetW, targetH;

  if (mode === 'custom') {
    targetW = Math.round(customW);
    targetH = Math.round(customH);
    if (!lockAspect) {
      // free aspect - use as-is
    } else {
      // preserve source aspect
      const srcAR = srcW / srcH;
      targetH = Math.round(targetW / srcAR);
    }
  } else if (mode === 'factor') {
    const factor = Math.max(1, Math.round(value));
    targetW = Math.round(srcW * factor);
    targetH = Math.round(srcH * factor);
  } else { // 'pixels'
    const targetPx = Math.max(1, Math.round(value));
    if (appliesTo === 'long') {
      if (srcW >= srcH) {
        targetW = targetPx;
        targetH = Math.round(targetPx * srcH / srcW);
      } else {
        targetH = targetPx;
        targetW = Math.round(targetPx * srcW / srcH);
      }
    } else { // 'short'
      if (srcW <= srcH) {
        targetW = targetPx;
        targetH = Math.round(targetPx * srcH / srcW);
      } else {
        targetH = targetPx;
        targetW = Math.round(targetPx * srcW / srcH);
      }
    }
  }

  // Snap
  if (snap === 'mult4') {
    targetW = Math.round(targetW / 4) * 4;
    targetH = Math.round(targetH / 4) * 4;
  } else if (snap === 'pow2') {
    targetW = Math.pow(2, Math.round(Math.log2(targetW)));
    targetH = Math.pow(2, Math.round(Math.log2(targetH)));
  }

  // Clamp to at least 1
  targetW = Math.max(1, targetW);
  targetH = Math.max(1, targetH);

  // Check onlyUpscale
  const scaleW = targetW / srcW;
  const scaleH = targetH / srcH;
  const scale = Math.min(scaleW, scaleH); // uniform scale factor
  if (onlyUpscale && (scaleW < 1 || scaleH < 1)) {
    return { w: srcW, h: srcH, scale: 1, capped: true, reason: 'onlyUpscale blocks downscaling' };
  }

  // Soft limits - warn but don't cap
  let capped = false;
  let reason = '';
  const longSide = Math.max(targetW, targetH);
  const pixels = targetW * targetH;

  if (longSide > UPSCALE_MAX_LONG_SIDE || pixels > UPSCALE_MAX_PIXELS) {
    capped = true; // flag for warning UI, but don't modify dimensions
    const parts = [];
    if (longSide > UPSCALE_MAX_LONG_SIDE) parts.push('long side ' + longSide + ' > ' + UPSCALE_MAX_LONG_SIDE);
    if (pixels > UPSCALE_MAX_PIXELS) parts.push('pixels ' + Math.round(pixels / 1000000) + 'MP > ' + Math.round(UPSCALE_MAX_PIXELS / 1000000) + 'MP');
    reason = parts.join('; ') + ' — process may fail on this device';
  }

  return { w: targetW, h: targetH, scale, capped, reason };
}

// ===== Worker Pool for Parallel Upscaling =====
function estimateTaskMemory(srcW, srcH, dstW, dstH) {
  const inputBytes = srcW * srcH * 4 * 4;
  const outputBytes = dstW * dstH * 4 * 4;
  const intermediateBytes = Math.max(srcW, dstW) * Math.max(srcH, dstH) * 4 * 4 * 2;
  return inputBytes + outputBytes + intermediateBytes;
}

const MAX_WORKER_MEMORY = 100 * 1024 * 1024;
const MAX_TOTAL_MEMORY = 300 * 1024 * 1024;

function initWorkerPool() {
  if (resamplerWorkers.length > 0) return;
  for (let i = 0; i < WORKER_COUNT; i++) {
    const worker = new Worker('/upscale-worker.js');
    worker.idle = true;
    resamplerWorkers.push(worker);
  }
}

function getIdleWorker() {
  return resamplerWorkers.find(w => w.idle);
}

function getMaxParallelWorkers(srcW, srcH, dstW, dstH) {
  const taskMem = estimateTaskMemory(srcW, srcH, dstW, dstH);
  const byWorkerLimit = Math.max(1, Math.floor(MAX_WORKER_MEMORY / taskMem));
  const byTotalLimit = Math.max(1, Math.floor(MAX_TOTAL_MEMORY / taskMem));
  return Math.min(WORKER_COUNT, byWorkerLimit, byTotalLimit);
}

function upscaleInWorker(srcCanvas, dstW, dstH, kernel, progressCb, useGPU = true, signal) {
  return new Promise(async (resolve, reject) => {
    // Try GPU upscaler first if available and enabled
    if (useGPU && gpuUpscaler && gpuUpscaler.backend !== 'cpu') {
      try {
        console.log('[Upscale] Using GPU backend:', gpuUpscaler.backend, '| kernel:', kernel, '| src:', srcCanvas.width, 'x', srcCanvas.height, '→ dst:', dstW, 'x', dstH);
        const resultCanvas = await gpuUpscaler.upscale(srcCanvas, dstW, dstH, kernel, progressCb, signal);
        resolve(resultCanvas);
        return;
      } catch (gpuErr) {
        console.warn('[Upscale] GPU upscale failed, falling back to CPU:', gpuErr);
        // Fall through to CPU
      }
    }

    // Check for cancellation before CPU fallback
    if (signal?.aborted) {
      reject(new Error('Cancelled'));
      return;
    }

    // CPU fallback
    initWorkerPool();
    resamplerCancelToken.cancelled = false;

    const ctx = srcCanvas.getContext('2d');
    const srcW = srcCanvas.width;
    const srcH = srcCanvas.height;
    const srcData = ctx.getImageData(0, 0, srcW, srcH).data;

    // Convert to Float32Array for transfer
    const floatData = new Float32Array(srcData.length);
    for (let i = 0; i < srcData.length; i++) floatData[i] = srcData[i];

    console.log('[Upscale] Dispatching kernel (CPU):', kernel, '| src:', srcW, 'x', srcH, '→ dst:', dstW, 'x', dstH);

    const task = { floatData, srcW, srcH, dstW, dstH, kernel, progressCb, resolve, reject };

    const worker = getIdleWorker();
    if (worker) {
      runTaskOnWorker(worker, task);
    } else {
      workerQueue.push(task);
    }
  });
}

function runTaskOnWorker(worker, task) {
  worker.idle = false;
  activeWorkers++;

  const { floatData, srcW, srcH, dstW, dstH, kernel, progressCb, resolve, reject } = task;

  // Track active task for cancellation
  activeTasks.set(worker, { resolve, reject });

  worker.onmessage = function(e) {
    const msg = e.data;
    if (msg.type === 'progress') {
      if (progressCb) progressCb(msg.progress);
    } else if (msg.type === 'done') {
      const resultCanvas = document.createElement('canvas');
      resultCanvas.width = msg.dstW;
      resultCanvas.height = msg.dstH;
      const resultCtx = resultCanvas.getContext('2d');
      const imageData = new ImageData(new Uint8ClampedArray(msg.data), msg.dstW, msg.dstH);
      resultCtx.putImageData(imageData, 0, 0);
      worker.idle = true;
      activeWorkers--;
      activeTasks.delete(worker);
      resolve(resultCanvas);
      processQueue();
    } else if (msg.type === 'error') {
      worker.idle = true;
      activeWorkers--;
      activeTasks.delete(worker);
      console.error('[Upscale] Worker error:', msg.error);
      reject(new Error(msg.error));
      processQueue();
    }
  };

  worker.onerror = function(e) {
    worker.idle = true;
    activeWorkers--;
    const task = activeTasks.get(worker);
    if (task) {
      activeTasks.delete(worker);
      task.reject(new Error('Worker error: ' + e.message));
    }
    processQueue();
  };

  worker.postMessage({
    srcData: floatData,
    srcW, srcH,
    dstW, dstH,
    kernel,
    cancelToken: resamplerCancelToken
  }, [floatData.buffer]);
}

function processQueue() {
  if (workerQueue.length === 0) return;
  const worker = getIdleWorker();
  if (!worker) return;

  // Check memory limit before starting next task
  const task = workerQueue[0]; // peek
  if (task) {
    const maxParallel = getMaxParallelWorkers(task.srcW, task.srcH, task.dstW, task.dstH);
    if (activeWorkers >= maxParallel) {
      return; // Wait for a worker to finish
    }
  }

  const nextTask = workerQueue.shift();
  runTaskOnWorker(worker, nextTask);
}

function cancelUpscale() {
  resamplerCancelToken.cancelled = true;
  // Abort current upscale operation (GPU + CPU)
  if (currentUpscaleController) {
    currentUpscaleController.abort();
    currentUpscaleController = null;
  }
  // Reject all active tasks first (so their promises settle)
  activeTasks.forEach((task, worker) => {
    task.reject(new Error('Cancelled'));
  });
  activeTasks.clear();
  // Terminate all active workers
  resamplerWorkers.forEach(w => {
    if (!w.idle) {
      w.terminate();
    }
  });
  resamplerWorkers = [];
  activeWorkers = 0;
  // Cancel all queued tasks
  workerQueue.forEach(task => task.reject(new Error('Cancelled')));
  workerQueue = [];
  // Reinitialize worker pool for future use
  initWorkerPool();
}

function terminateWorkerPool() {
  resamplerWorkers.forEach(w => w.terminate());
  resamplerWorkers = [];
}

// ===== Upscale Selected Maps =====
function getTargetCanvasIds(targetMaps) {
  const map = {
    'all': ['canvas-albedo', 'canvas-normal', 'canvas-roughness', 'canvas-ao', 'canvas-emissive', 'canvas-curvature', 'canvas-specular', 'canvas-bump', 'canvas-metallic', 'canvas-alpha'],
    'albedo': ['canvas-albedo'],
    'normal': ['canvas-normal'],
    'albedo-normal': ['canvas-albedo', 'canvas-normal'],
    'color': ['canvas-albedo', 'canvas-emissive', 'canvas-specular'],
    'data': ['canvas-normal', 'canvas-roughness', 'canvas-ao', 'canvas-curvature', 'canvas-bump', 'canvas-metallic', 'canvas-alpha']
  };
  return map[targetMaps] || [];
}

async function upscaleSelectedMaps(targetMaps, dstW, dstH, filter, upscaleOpts = {}) {
  const st = document.getElementById("tex-status");
  const applyBtn = document.getElementById('tex-upscale-apply');
  const cancelBtn = document.getElementById('tex-upscale-cancel');
  const progressCb = upscaleOpts.progressCb;

  // Create AbortController for this upscale operation
  currentUpscaleController = new AbortController();
  const signal = currentUpscaleController.signal;

  const chainFilter = upscaleOpts.chainFilter;
  const filter2 = upscaleOpts.filter2;
  const totalPasses = chainFilter && filter2 !== 'none' ? 2 : 1;

  // Use progressCb if provided, otherwise fall back to old status element
  function updateStatus(htmlOrText, isHtml = true) {
    if (progressCb) {
      if (isHtml) {
        st.innerHTML = htmlOrText;
      } else {
        st.textContent = htmlOrText;
      }
    } else {
      if (isHtml) {
        st.innerHTML = htmlOrText;
      } else {
        st.textContent = htmlOrText;
      }
    }
  }

  // Track if operation was cancelled
  let wasCancelled = false;

  updateStatus('<div class="tex-loading-wrap"><div class="tex-spinner"></div><div class="tex-loading-text"><span data-t-id="Upscaling selected maps..." data-t-en="Upscaling selected maps...">Upscaling selected maps...</span></div></div>');
  if (applyBtn) applyBtn.style.display = 'none';
  if (cancelBtn) cancelBtn.style.display = 'block';

  // Determine which canvases to upscale
  const canvasIds = getTargetCanvasIds(targetMaps);
  if (canvasIds.length === 0) {
    if (applyBtn) applyBtn.style.display = 'block';
    if (cancelBtn) cancelBtn.style.display = 'none';
    updateStatus("✓ Texture loaded: " + dstW + "x" + dstH + " (no maps to upscale)", false);
    return;
  }

  // Use original map dimensions to estimate memory and determine concurrency
  const firstKey = canvasIds[0].replace('canvas-', '');
  const firstOriginalMap = texOriginalMaps[firstKey];
  const firstCanvas = document.getElementById(canvasIds[0]);
  const srcW = firstOriginalMap ? firstOriginalMap.width : (firstCanvas ? firstCanvas.width : dstW);
  const srcH = firstOriginalMap ? firstOriginalMap.height : (firstCanvas ? firstCanvas.height : dstH);
  const maxConcurrent = getMaxParallelWorkers(srcW, srcH, dstW, dstH);

  let completed = 0;
  const totalMaps = canvasIds.length * totalPasses;
  let running = 0;
  let index = 0;

  // Process maps with controlled concurrency
  async function processNext(pass = 1) {
    const currentFilter = pass === 1 ? filter : filter2;
    const passLabel = totalPasses > 1 ? ' (pass ' + pass + '/' + totalPasses + ')' : '';

    while (index < canvasIds.length && running < maxConcurrent && !signal.aborted) {
      const canvasId = canvasIds[index++];
      const canvas = document.getElementById(canvasId);
      if (!canvas) continue;

      running++;

      // Use original map data as source (prevents cumulative upscaling on repeated clicks)
      const key = canvasId.replace('canvas-', '');
      const originalMap = texOriginalMaps[key];
      let srcCanvas;
      if (originalMap) {
        // Create source canvas from stored original map data
        srcCanvas = document.createElement('canvas');
        srcCanvas.width = originalMap.width;
        srcCanvas.height = originalMap.height;
        const srcCtx = srcCanvas.getContext('2d');
        const imageData = new ImageData(originalMap.data, originalMap.width, originalMap.height);
        srcCtx.putImageData(imageData, 0, 0);
      } else {
        // Fallback to current canvas if original not available
        srcCanvas = document.createElement('canvas');
        srcCanvas.width = canvas.width;
        srcCanvas.height = canvas.height;
        const srcCtx = srcCanvas.getContext('2d');
        srcCtx.drawImage(canvas, 0, 0);
      }

      try {
        const upscaledCanvas = await upscaleInWorker(srcCanvas, dstW, dstH, currentFilter, (progress) => {
          // Don't update status if cancelled
          if (signal?.aborted) return;
          const pct = Math.round(((completed + progress) / totalMaps) * 100);
          if (progressCb) {
            progressCb(pct / 100); // progressCb expects 0-1
          }
          updateStatus('<div class="tex-loading-wrap"><div class="tex-spinner"></div><div class="tex-loading-text">Upscaling ' + canvasId.replace('canvas-', '').toUpperCase() + passLabel + '... ' + pct + '%</div></div>');
        }, upscaleOpts.useGPU !== false, signal);
        canvas.width = upscaledCanvas.width;
        canvas.height = upscaledCanvas.height;
        const ctx = canvas.getContext('2d');
        ctx.drawImage(upscaledCanvas, 0, 0);
      } catch (err) {
        console.warn('⚠️ Failed to upscale ' + canvasId + passLabel + ':', err);
      } finally {
        completed++;
        running--;
        // Process next in queue
        if (index < canvasIds.length) {
          await processNext(pass);
        }
      }
    }

    // If this pass is done and there's a second pass, start it
    if (pass === 1 && totalPasses > 1) {
      index = 0;
      await processNext(2);
    }
  }

  // Start initial batch
  await processNext();

  // Wait for all to complete, but check for cancellation
  while (completed < totalMaps && !signal.aborted) {
    await new Promise(r => setTimeout(r, 50));
  }

  // If cancelled, show cancelled message and throw
  if (signal.aborted) {
    wasCancelled = true;
    if (applyBtn) applyBtn.style.display = 'block';
    if (cancelBtn) cancelBtn.style.display = 'none';
    const cancelledMsg = "✕ Upscale cancelled";
    updateStatus(cancelledMsg, false);
    if (typeof setTexStatus === 'function') {
      setTexStatus(cancelledMsg, 'error');
    }
    throw new Error('Cancelled');
  }

  if (applyBtn) applyBtn.style.display = 'block';
  if (cancelBtn) cancelBtn.style.display = 'none';

  const successMsg = "✓ Texture loaded: " + dstW + "x" + dstH + " (selected maps upscaled)";
  updateStatus(successMsg, false);
  // Also update via setTexStatus to ensure new status bar is in sync
  if (typeof setTexStatus === 'function') {
    setTexStatus(successMsg, 'success');
  }
}

function cancelTexUpscale() {
  cancelUpscale();
  const applyBtn = document.getElementById('tex-upscale-apply') || document.getElementById('btn-upscale-apply');
  const cancelBtn = document.getElementById('tex-upscale-cancel') || document.getElementById('btn-upscale-cancel');
  const st = document.getElementById('tex-status') || document.getElementById('main-status-text');
  if (applyBtn) applyBtn.style.display = 'block';
  if (cancelBtn) cancelBtn.style.display = 'none';
  if (st) st.textContent = '✕ Upscale cancelled';
}

// ===== Ensure Upscaled =====
async function ensureUpscaled(targetMaps) {
  if (!window.texCanvas) return;
  const upscaleOpts = window.texUpscale ? window.texUpscale.getOpts() : null;
  if (!upscaleOpts || upscaleOpts.mode === 'off') return;

  const canvasIds = getTargetCanvasIds(targetMaps);
  if (canvasIds.length === 0) return;

  // Calculate expected destination dimensions
  const srcW = window.texCanvas.width;
  const srcH = window.texCanvas.height;
  const size = computeUpscaleSize(srcW, srcH, upscaleOpts);
  let dstW = size.w;
  let dstH = size.h;
  const MAX_LONG = 8192;
  if (dstW > MAX_LONG || dstH > MAX_LONG) {
    const scale = Math.min(MAX_LONG / dstW, MAX_LONG / dstH);
    dstW = Math.round(dstW * scale);
    dstH = Math.round(dstH * scale);
  }

  // Check if first canvas already matches expected size (already upscaled)
  const firstCanvas = document.getElementById(canvasIds[0]);
  if (firstCanvas && firstCanvas.width === dstW && firstCanvas.height === dstH) {
    return; // Already upscaled
  }

  // Check if maps have been generated (canvas dimensions should match source texture at original resolution)
  // If maps haven't been generated, the canvases will be 1x1 (cleared in resetTextureState)
  if (firstCanvas && (firstCanvas.width !== srcW || firstCanvas.height !== srcH)) {
    const status = document.getElementById("tex-status") || document.getElementById('main-status-text');
    if (status) status.textContent = "✕ Please generate maps first before upscaling";
    throw new Error("Maps not generated. Please click 'GENERATE MAPS' first.");
  }

  // Need to apply upscale (maps exist at original resolution, need to upscale)
  await applyTexUpscale();
}

// ===== Apply Upscale =====
function applyTexUpscale() {
  if (!window.texCanvas) {
    setTexStatus('Generate maps first', 'error');
    return Promise.reject(new Error('No texture loaded'));
  }
  const upscaleOpts = window.texUpscale ? window.texUpscale.getOpts() : null;
  if (!upscaleOpts || upscaleOpts.mode === 'off') {
    const statusText = document.getElementById('tex-upscale-status-text') || document.getElementById('upscale-status-text');
    if (statusText) statusText.textContent = 'No upscale selected';
    return Promise.reject(new Error('No upscale selected'));
  }

  // Show upscale status - support both ID sets
  const statusEl = document.getElementById('tex-upscale-status') || document.getElementById('upscale-status');
  const statusText = document.getElementById('tex-upscale-status-text') || document.getElementById('upscale-status-text');
  const applyBtn = document.getElementById('tex-upscale-apply') || document.getElementById('btn-upscale-apply');
  const cancelBtn = document.getElementById('tex-upscale-cancel') || document.getElementById('btn-upscale-cancel');
  const downloadBtn = document.getElementById('tex-upscale-download') || document.getElementById('btn-upscale-download');
  const downloadZipBtn = document.getElementById('tex-upscale-download-zip') || document.getElementById('btn-upscale-download-zip');
  const downloadSingleBtn = document.getElementById('tex-upscale-download-single') || document.getElementById('btn-upscale-download-single');

  if (statusEl) statusEl.style.display = 'flex';
  if (statusText) statusText.textContent = 'Preparing upscale...';
  if (applyBtn) applyBtn.style.display = 'none';
  if (cancelBtn) cancelBtn.style.display = 'block';
  if (downloadBtn) downloadBtn.disabled = true;
  if (downloadZipBtn) downloadZipBtn.disabled = true;
  if (downloadSingleBtn) downloadSingleBtn.disabled = true;

  // Check if maps have been generated before upscaling
  const canvasIds = getTargetCanvasIds(upscaleOpts.targetMaps || 'all');
  if (canvasIds.length === 0) {
    setTexStatus('✕ No maps to upscale', 'error');
    return Promise.reject(new Error('No maps to upscale'));
  }
  const firstCanvas = document.getElementById(canvasIds[0]);
  if (firstCanvas && (firstCanvas.width !== window.texCanvas.width || firstCanvas.height !== window.texCanvas.height)) {
    setTexStatus('✕ Please generate maps first before upscaling', 'error');
    return Promise.reject(new Error('Maps not generated. Please click "GENERATE MAPS" first.'));
  }

  // Get target maps from options
  const targetMaps = upscaleOpts.targetMaps || 'all';
  const filter = upscaleOpts.filter || 'lanczos3';
  const chainFilter = upscaleOpts.chainFilter;
  const filter2 = upscaleOpts.filter2;
  const useGPU = upscaleOpts.useGPU !== false;

  // Calculate destination dimensions using computeUpscaleSize (handles factor, custom, snap, caps)
  const srcW = window.texCanvas.width;
  const srcH = window.texCanvas.height;
  const size = computeUpscaleSize(srcW, srcH, upscaleOpts);
  let dstW = size.w;
  let dstH = size.h;
  if (size.capped && size.reason) {
    setTexStatus('⚠ ' + size.reason, 'warning');
  }

  // Cap at 8192 on long side
  const MAX_LONG = 8192;
  if (dstW > MAX_LONG || dstH > MAX_LONG) {
    const scale = Math.min(MAX_LONG / dstW, MAX_LONG / dstH);
    dstW = Math.round(dstW * scale);
    dstH = Math.round(dstH * scale);
    setTexStatus('⚠ Output capped at 8192px long side', 'warning');
  }

  // Upscale selected maps - return the promise so callers can await it
  return upscaleSelectedMaps(targetMaps, dstW, dstH, filter, {
    chainFilter,
    filter2,
    useGPU,
    progressCb: (p) => {
      if (statusText) statusText.textContent = `Upscaling... ${Math.round(p * 100)}%`;
    }
  }).then(() => {
    if (applyBtn) applyBtn.style.display = 'block';
    if (cancelBtn) cancelBtn.style.display = 'none';
    if (downloadBtn) downloadBtn.disabled = false;
    if (downloadZipBtn) downloadZipBtn.disabled = false;
    if (downloadSingleBtn) downloadSingleBtn.disabled = false;
    if (statusText) statusText.textContent = `✓ Upscaled ${targetMaps} to ${dstW}x${dstH}`;
    setTexStatus(`✓ Upscaled ${targetMaps} to ${dstW}x${dstH}`, 'success');

    // Update map badges
    const upscaledKeys = getTargetCanvasIds(targetMaps).map(id => id.replace('canvas-', ''));
    updateTexMapBadges(upscaledKeys);

    // Update texBaseData for upscaled maps so subsequent adjustments use upscaled resolution
    const canvasIds = getTargetCanvasIds(targetMaps);
    canvasIds.forEach(canvasId => {
      const canvas = document.getElementById(canvasId);
      if (canvas) {
        const key = canvasId.replace('canvas-', '');
        const ctx = canvas.getContext('2d');
        texBaseData[key] = ctx.getImageData(0, 0, canvas.width, canvas.height);
      }
    });

    // Also refresh thumbnails to show upscaled content
    populateTexMapGrid();
  }).catch(err => {
    console.error('[Apply Upscale] Error:', err);
    if (applyBtn) applyBtn.style.display = 'block';
    if (cancelBtn) cancelBtn.style.display = 'none';
    if (statusText) statusText.textContent = '✕ Error: ' + err.message;
    setTexStatus('✕ Error: ' + err.message, 'error');
    throw err;
  });
}

// ===== Map Grid =====
function populateTexMapGrid() {
  const grid = document.getElementById('tex-maps-grid') || document.getElementById('maps-grid');
  if (!grid) return;

  const allMaps = [
    { id: 'canvas-albedo', label: 'ALBEDO', key: 'albedo' },
    { id: 'canvas-normal', label: 'NORMAL', key: 'normal' },
    { id: 'canvas-roughness', label: 'ROUGHNESS', key: 'roughness' },
    { id: 'canvas-ao', label: 'AO', key: 'ao' },
    { id: 'canvas-emissive', label: 'EMISSIVE', key: 'emissive' },
    { id: 'canvas-curvature', label: 'CURVATURE', key: 'curvature' },
    { id: 'canvas-specular', label: 'SPECULAR', key: 'specular' },
    { id: 'canvas-bump', label: 'BUMP', key: 'bump' },
    { id: 'canvas-metallic', label: 'METALLIC', key: 'metallic' },
    { id: 'canvas-alpha', label: 'ALPHA', key: 'alpha' }
  ];

  // Filter maps based on which ones were actually generated (canvas has valid dimensions > 1x1)
  const maps = allMaps.filter(map => {
    const canvas = document.getElementById(map.id);
    return canvas && canvas.width > 1 && canvas.height > 1;
  });

  grid.innerHTML = '';

  maps.forEach(map => {
    const canvas = document.getElementById(map.id);
    if (!canvas) return;

    const card = document.createElement('button');
    card.className = 'tex-map-card';
    card.dataset.mapKey = map.key;
    card.onclick = (e) => selectTexPreviewNew(e, map.id, map.label, map.key);

    // Set aspect-ratio on the wrap to match source image
    const ar = canvas.width / canvas.height;
    card.innerHTML = `
      <div class="tex-map-canvas-wrap" style="aspect-ratio: ${ar};">
        <canvas class="tex-map-canvas" id="${map.id}-thumb" width="${canvas.width}" height="${canvas.height}"></canvas>
        <div class="tex-map-overlay"><span data-t-id="PREVIEW" data-t-en="PREVIEW">PREVIEW</span></div>
      </div>
      <div class="tex-map-label">${map.label}<span class="tex-map-badge" style="display:none"></span></div>
    `;

    // Draw thumbnail
    const thumb = card.querySelector('#' + map.id + '-thumb');
    const tctx = thumb.getContext('2d');
    tctx.drawImage(canvas, 0, 0, thumb.width, thumb.height);

    grid.appendChild(card);
  });

  // Update count - support both ID sets
  const countEl = document.getElementById('tex-maps-count') || document.getElementById('maps-count');
  if (countEl) countEl.textContent = maps.length + '/10';

  // Auto-select previously active map, or first available map
  let targetCard = null;
  if (typeof texActiveMap !== 'undefined' && texActiveMap) {
    const activeCanvasId = TEX_MAP_KEYS[texActiveMap];
    if (activeCanvasId) {
      targetCard = grid.querySelector('.tex-map-card[data-map-key="' + texActiveMap + '"]');
    }
  }
  if (!targetCard) {
    targetCard = grid.querySelector('.tex-map-card');
  }
  if (targetCard) {
    targetCard.classList.add('selected');
    const targetId = targetCard.querySelector('canvas').id.replace('-thumb', '');
    const targetLabel = targetCard.querySelector('.tex-map-label').textContent.replace(/[⚡✓].*/, '').trim();
    const targetKey = targetCard.dataset.mapKey;
    selectTexPreviewNew(null, targetId, targetLabel, targetKey);
  }
}

// ===== Update Map Badges =====
function updateTexMapBadges(upscaledKeys) {
  document.querySelectorAll('.tex-map-card').forEach(card => {
    const key = card.dataset.mapKey;
    const badge = card.querySelector('.tex-map-badge');
    if (upscaledKeys && upscaledKeys.includes(key)) {
      badge.textContent = '✓ UPSCALED';
      badge.style.display = 'inline-block';
      badge.className = 'tex-map-badge upscaled';
      card.classList.add('upscaled');
    } else if (card.classList.contains('generating')) {
      badge.textContent = '⟳';
      badge.style.display = 'inline-block';
      badge.className = 'tex-map-badge pending';
      card.classList.remove('upscaled');
    } else {
      badge.style.display = 'none';
      badge.className = 'tex-map-badge';
      card.classList.remove('upscaled');
    }
  });
}

// ===== Download Functions =====
async function downloadUpscaledMaps() {
  if (!texCanvas) {
    showToast('Upload texture first before download', 'error');
    return;
  }
  const upscaleOpts = window.texUpscale ? window.texUpscale.getOpts() : null;
  if (!upscaleOpts || upscaleOpts.mode === 'off') {
    showToast('Select upscale mode first (not "Off")', 'error');
    return;
  }

  const status = document.getElementById("tex-status") || document.getElementById('main-status-text');
  status.textContent = "Preparing download...";

  // Get target maps from new UI - support both ID sets
  const targetsSelect = document.getElementById('tex-upscale-targets') || document.getElementById('upscale-targets');
  const targetMaps = targetsSelect ? targetsSelect.value : 'all';

  // Get the canvas IDs that were upscaled
  const canvasIds = getTargetCanvasIds(targetMaps);

  // Create ZIP from the already-upscaled canvases
  const JSZip = window.JSZip;
  if (!JSZip) {
    status.textContent = "JSZip not loaded";
    return;
  }
  const zip = new JSZip();
  let dstW = 0, dstH = 0;
  try {
    // Ensure upscale is applied before downloading
    await ensureUpscaled(targetMaps);
    for (const canvasId of canvasIds) {
      const canvas = document.getElementById(canvasId);
      if (!canvas) continue;
      // Debug: log canvas info
      console.log('[Download] Canvas:', canvasId, 'size:', canvas.width, 'x', canvas.height);
      const ctx = canvas.getContext('2d');
      const imgData = ctx.getImageData(0, 0, Math.min(10, canvas.width), Math.min(10, canvas.height));
      console.log('[Download] First 10x10 pixels:', imgData.data.slice(0, 40));
      // Use first canvas dimensions for filename
      if (dstW === 0) { dstW = canvas.width; dstH = canvas.height; }
      const mapId = canvasId.replace('canvas-', '');
      const blob = await new Promise(r => canvas.toBlob(r, "image/png"));
      if (!blob) { console.error('[Download] toBlob returned null for', canvasId); continue; }
      console.log('[Download] Blob size:', blob.size, 'type:', blob.type);
      zip.file(texOriginalName + "_" + mapId + ".png", blob);
    }
    const content = await zip.generateAsync({ type: "blob", compression: "DEFLATE", compressionOptions: { level: 6 } });
    const a = Object.assign(document.createElement("a"), {
      href: URL.createObjectURL(content),
      download: texOriginalName + "_upscaled_" + dstW + "x" + dstH + ".zip"
    });
    a.click(); URL.revokeObjectURL(a.href);
    status.textContent = "✓ Upscaled maps downloaded!";
    showToast('Upscaled maps downloaded!', 'success');
  } catch (e) {
    console.error('[Download Upscaled] Error:', e);
    status.textContent = "✕ Error: " + e.message;
    showToast('Error: ' + e.message, 'error');
  }
}

async function downloadSingleUpscaledMap() {
  if (!texCanvas) {
    showToast('Upload texture first before download', 'error');
    return;
  }
  const upscaleOpts = window.texUpscale ? window.texUpscale.getOpts() : null;
  if (!upscaleOpts || upscaleOpts.mode === 'off') {
    showToast('Select upscale mode first (not "Off")', 'error');
    return;
  }

  // Use the single map dropdown in upscale card - support both ID sets
  const singleSelect = document.getElementById("tex-upscale-single-map") || document.getElementById("upscale-single-map");
  if (!singleSelect) {
    showToast('Map dropdown not found', 'error');
    return;
  }
  const mapId = singleSelect.value;

  const status = document.getElementById("tex-status") || document.getElementById('main-status-text');
  status.textContent = "Preparing download...";

  try {
    // Ensure upscale is applied before downloading
    await ensureUpscaled(mapId);

    // Get the already-upscaled canvas from DOM
    const canvas = document.getElementById('canvas-' + mapId);
    if (!canvas) {
      throw new Error("Canvas not found for map: " + mapId);
    }
    const dstW = canvas.width;
    const dstH = canvas.height;

    // Debug: log canvas info
    console.log('[Download Single] Canvas: canvas-' + mapId, 'size:', dstW, 'x', dstH);
    const ctx = canvas.getContext('2d');
    const imgData = ctx.getImageData(0, 0, Math.min(10, dstW), Math.min(10, dstH));
    console.log('[Download Single] First 10x10 pixels:', imgData.data.slice(0, 40));

    const blob = await new Promise(r => canvas.toBlob(r, "image/png"));
    if (!blob) { console.error('[Download Single] toBlob returned null'); status.textContent = "✕ Blob is null"; return; }
    console.log('[Download Single] Blob size:', blob.size, 'type:', blob.type);
    const a = Object.assign(document.createElement("a"), {
      href: URL.createObjectURL(blob),
      download: texOriginalName + "_" + mapId + "_upscaled_" + dstW + "x" + dstH + ".png"
    });
    a.click(); URL.revokeObjectURL(a.href);
    status.textContent = `✓ ${mapId} upscaled (${dstW}x${dstH}) downloaded!`;
    showToast(`${mapId} upscaled downloaded!`, 'success');
  } catch (e) {
    console.error('[Download Single] Error:', e);
    status.textContent = "✕ Error: " + e.message;
    showToast('Error: ' + e.message, 'error');
  }
}

async function downloadAllMapsZip() {
  if (!texCanvas) {
    showToast('Upload texture first before download', 'error');
    return;
  }
  const status = document.getElementById("tex-status");
  status.textContent = "Generating ZIP...";

  const JSZip = window.JSZip;
  if (!JSZip) {
    status.textContent = "JSZip not loaded";
    return;
  }
  const zip = new JSZip();
  const ids = ["albedo", "normal", "roughness", "ao", "emissive", "curvature", "specular", "bump", "metallic", "alpha"];
  for (const id of ids) {
    const c = document.getElementById("canvas-" + id);
    if (!c) continue;
    const blob = await new Promise(r => c.toBlob(r, "image/png"));
    zip.file(texOriginalName + "_" + id + ".png", blob);
  }
  const content = await zip.generateAsync({ type: "blob", compression: "DEFLATE", compressionOptions: { level: 6 } });
  const a = Object.assign(document.createElement("a"), {
    href: URL.createObjectURL(content),
    download: texOriginalName + "_maps.zip"
  });
  a.click(); URL.revokeObjectURL(a.href);
  status.textContent = "✓ All maps downloaded!";
  showToast('All maps downloaded!', 'success');
}

function downloadSingleMap() {
  if (!texCanvas) {
    showToast('Upload texture first before download', 'error');
    return;
  }
  const id = document.getElementById("single-map-select").value;
  const c = document.getElementById("canvas-" + id);
  if (!c) return;
  c.toBlob(blob => {
    const a = Object.assign(document.createElement("a"), {
      href: URL.createObjectURL(blob),
      download: texOriginalName + "_" + id + ".png"
    });
    a.click(); URL.revokeObjectURL(a.href);
  }, "image/png");
}

function downloadTextures() {
  downloadAllMapsZip();
}

// ===== Bake Preview =====
function drawBakePreview(canvasId, sourceCanvas) {
  const target = document.getElementById(canvasId);
  if (!target || !sourceCanvas) return;
  target.width = sourceCanvas.width;
  target.height = sourceCanvas.height;
  target.getContext("2d").drawImage(sourceCanvas, 0, 0);
}

async function previewBakeAll() {
  if (!texCanvas) { return; }
  const st = document.getElementById("bake-status");
  if (st) st.innerHTML = '<div class="tex-loading-wrap"><div class="tex-spinner"></div><div class="tex-loading-text">Baking 4 versions (' + texCanvas.width + 'x' + texCanvas.height + ')... Please wait.</div></div>';
  await new Promise(r => setTimeout(r, 50));
  const w = texCanvas.width, h = texCanvas.height;
  function getD(id) {
    const c = document.getElementById("canvas-" + id);
    return c ? c.getContext("2d").getImageData(0, 0, w, h).data : new Uint8ClampedArray(w * h * 4);
  }
  function newC() { const c = document.createElement("canvas"); c.width = w; c.height = h; return c; }
  function packORM(aoData, roughData, metalData) {
    const c = newC(), ctx = c.getContext("2d"), d = ctx.createImageData(w, h);
    for (let i = 0; i < aoData.length; i += 4) {
      d.data[i] = aoData[i];     // R = Occlusion
      d.data[i + 1] = roughData[i];  // G = Roughness
      d.data[i + 2] = metalData[i];  // B = Metallic
      d.data[i + 3] = 255;
    }
    ctx.putImageData(d, 0, 0);
    return c;
  }

  const alb = getD("albedo"), ao = getD("ao"), emi = getD("emissive");
  const nrm = getD("normal"), bmp = getD("bump");
  const rgh = getD("roughness"), spec = getD("specular"), met = getD("metallic"), curv = getD("curvature");

  // ── BAKED 1: PRISMA 3D ──
  const p1 = newC(), xp1 = p1.getContext("2d"), dp1 = xp1.createImageData(w, h);
  for (let i = 0; i < alb.length; i += 4) {
    dp1.data[i] = Math.min(255, (alb[i] * ao[i] / 255) + emi[i] * 0.2);
    dp1.data[i + 1] = Math.min(255, (alb[i + 1] * ao[i + 1] / 255) + emi[i + 1] * 0.2);
    dp1.data[i + 2] = Math.min(255, (alb[i + 2] * ao[i + 2] / 255) + emi[i + 2] * 0.2);
    dp1.data[i + 3] = 255;
  }
  xp1.putImageData(dp1, 0, 0);

  const p2 = newC(), xp2 = p2.getContext("2d"), dp2 = xp2.createImageData(w, h);
  for (let i = 0; i < nrm.length; i += 4) {
    dp2.data[i] = Math.min(255, nrm[i] * 0.8 + bmp[i] * 0.2);
    dp2.data[i + 1] = Math.min(255, nrm[i + 1] * 0.8 + bmp[i + 1] * 0.2);
    dp2.data[i + 2] = Math.min(255, nrm[i + 2] * 0.8 + bmp[i + 2] * 0.2);
    dp2.data[i + 3] = 255;
  }
  xp2.putImageData(dp2, 0, 0);

  const p3 = newC(), xp3 = p3.getContext("2d"), dp3 = xp3.createImageData(w, h);
  for (let i = 0; i < rgh.length; i += 4) {
    const refl = 255 - rgh[i];
    const v = Math.min(255, refl * 0.5 + spec[i] * 0.2 + met[i] * 0.2 + curv[i] * 0.1);
    dp3.data[i] = dp3.data[i + 1] = dp3.data[i + 2] = v;
    dp3.data[i + 3] = 255;
  }
  xp3.putImageData(dp3, 0, 0);

  drawBakePreview("bake-p3d-1", p1);
  drawBakePreview("bake-p3d-2", p2);
  drawBakePreview("bake-p3d-3", p3);

  // ── BAKED 2: BLENDER ──
  const blenderBase = document.getElementById("canvas-albedo");
  const blenderNormal = document.getElementById("canvas-normal");
  const blenderORM = packORM(ao, rgh, met);
  drawBakePreview("bake-blender-1", blenderBase);
  drawBakePreview("bake-blender-2", blenderNormal);
  drawBakePreview("bake-blender-3", blenderORM);

  // ── BAKED 3: ROBLOX STUDIO ──
  drawBakePreview("bake-studio-1", document.getElementById("canvas-albedo"));
  drawBakePreview("bake-studio-2", document.getElementById("canvas-normal"));
  drawBakePreview("bake-studio-3", document.getElementById("canvas-roughness"));
  drawBakePreview("bake-studio-4", document.getElementById("canvas-metallic"));

  // ── BAKED 4: UNREAL ENGINE ──
  const unrealBase = document.getElementById("canvas-albedo");
  const unrealNormal = document.getElementById("canvas-normal");
  const unrealORM = packORM(ao, rgh, met);
  drawBakePreview("bake-unreal-1", unrealBase);
  drawBakePreview("bake-unreal-2", unrealNormal);
  drawBakePreview("bake-unreal-3", unrealORM);

  // Show all 4 bake sections
  ['tex-bake-prisma', 'tex-bake-blender', 'tex-bake-studio', 'tex-bake-unreal'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.style.display = "block";
  });

  bakedCanvases = {
    prisma: { c1: p1, c2: p2, c3: p3 },
    blender: { base: blenderBase, normal: blenderNormal, orm: blenderORM },
    unreal: { base: unrealBase, normal: unrealNormal, orm: unrealORM }
  };

  if (st) st.innerHTML = "✓ 4 versions ready! Pick the one for your software.";
}

// ===== RGB Packed Export =====
function populateRGBASelects() {
  const maps = [
    { id: "none", label: "None (0)" },
    { id: "albedo", label: "Albedo" },
    { id: "normal", label: "Normal" },
    { id: "roughness", label: "Roughness" },
    { id: "ao", label: "AO" },
    { id: "emissive", label: "Emissive" },
    { id: "curvature", label: "Curvature" },
    { id: "specular", label: "Specular" },
    { id: "bump", label: "Bump" },
    { id: "metallic", label: "Metallic" },
    { id: "alpha", label: "Alpha" }
  ];
  const defaults = { "rgba-r": "roughness", "rgba-g": "metallic", "rgba-b": "ao", "rgba-a": "alpha" };
  ["rgba-r", "rgba-g", "rgba-b", "rgba-a"].forEach(id => {
    const sel = document.getElementById(id);
    if (!sel) return;
    sel.innerHTML = "";
    maps.forEach(m => {
      const o = document.createElement("option");
      o.value = m.id;
      o.textContent = m.id === "none" ? "None (0)" : m.label;
      if (m.id === defaults[id]) o.selected = true;
      sel.appendChild(o);
    });
  });
}

function generateRGBAPacked() {
  if (!texCanvas) return;
  const st = document.getElementById("rgba-status");
  if (st) st.innerHTML = '<div class="tex-loading-wrap"><div class="tex-spinner"></div><div class="tex-loading-text">Generating packed texture...</div></div>';

  setTimeout(() => {
    const w = texCanvas.width, h = texCanvas.height;
    function getData(id) {
      if (id === "none") return null;
      const c = document.getElementById("canvas-" + id);
      return c ? c.getContext("2d").getImageData(0, 0, w, h).data : null;
    }
    const rData = getData(document.getElementById("rgba-r").value);
    const gData = getData(document.getElementById("rgba-g").value);
    const bData = getData(document.getElementById("rgba-b").value);
    const aData = getData(document.getElementById("rgba-a").value);

    const canvas = document.createElement("canvas");
    canvas.width = w; canvas.height = h;
    const ctx = canvas.getContext("2d");
    const imgData = ctx.createImageData(w, h);

    for (let i = 0; i < imgData.data.length; i += 4) {
      imgData.data[i] = rData ? rData[i] : 0;
      imgData.data[i + 1] = gData ? gData[i] : 0;
      imgData.data[i + 2] = bData ? bData[i] : 0;
      imgData.data[i + 3] = aData ? aData[i] : 255;
    }
    ctx.putImageData(imgData, 0, 0);
    rgbaPackedCanvas = canvas;

    const preview = document.getElementById("rgba-preview-canvas");
    if (preview) {
      preview.width = w; preview.height = h;
      preview.getContext("2d").drawImage(canvas, 0, 0);
      preview.style.display = "block";
    }

    const downloadBtn = document.getElementById("rgba-download-btn");
    if (downloadBtn) downloadBtn.style.display = "block";
    if (st) st.textContent = "✓ Packed texture ready! Click Download to save.";
  }, 50);
}

function downloadRGBAPacked() {
  if (!rgbaPackedCanvas) return;
  rgbaPackedCanvas.toBlob(blob => {
    const a = Object.assign(document.createElement("a"), {
      href: URL.createObjectURL(blob),
      download: texOriginalName + "_packed_rgba.png"
    });
    a.click(); URL.revokeObjectURL(a.href);
    const st = document.getElementById("rgba-status");
    if (st) st.textContent = "✓ Download complete!";
  }, "image/png");
}

// ===== Texture Load =====
function createWorkingCanvas(img, url) {
  // Create canvas at original resolution (no upscaling in loadTexture)
  const canvas = document.createElement('canvas');
  canvas.width = img.width;
  canvas.height = img.height;
  const ctx = canvas.getContext('2d');
  ctx.drawImage(img, 0, 0);

  texCanvas = canvas;
  window.texCanvas = canvas;
  URL.revokeObjectURL(url);

  setTexStatus('Texture loaded: ' + img.width + 'x' + img.height, 'success');
}

async function loadTexture(event) {
  const file = event.target.files[0];
  if (!file) return;
  texOriginalName = file.name.replace(/\.[^/.]+$/, "").replace(/[^a-zA-Z0-9_\-]/g, "_") || "texture";
  setTexStatus('Loading texture...', 'loading');

  // Reset previous state when loading new texture
  resetTextureState();

  const img = new Image();
  const url = URL.createObjectURL(file);
  img.onload = function() {
    if (img.width >= 4096 || img.height >= 4096) {
      pendingTexImg = img; pendingTexUrl = url;
      // Note: Warning dialog handling would need to be implemented in UI
      console.warn('Large texture:', img.width + 'x' + img.height);
    }
    // Reset upscale to Off for each new texture UNLESS auto-upscale is enabled - support both ID sets
    const upscaleSimpleEl = document.getElementById('tex-upscale-simple') || document.getElementById('upscale-simple');
    const upscaleAutoEl = document.getElementById('tex-upscale-auto') || document.getElementById('upscale-auto');
    if (upscaleSimpleEl && (!upscaleAutoEl || !upscaleAutoEl.checked)) {
      upscaleSimpleEl.value = 'off';
    }
    // Store original for re-processing with different upscale settings
    window.texOriginalImg = img;
    window.texOriginalUrl = url;
    window.texOriginalName = texOriginalName;

    // Create working canvas immediately (normal path)
    createWorkingCanvas(img, url);

    // Update source preview (new UI) - enables GENERATE MAPS button
    updateTexSourcePreview(img, file);

    // Show upscale section for all textures (new UI)
    const upscaleSection = document.getElementById('tex-section-upscale') || document.getElementById('section-upscale');
    if (upscaleSection) upscaleSection.style.display = 'block';

    // Auto-generate maps and upscale on import if "Auto-upscale on Import" is checked - support both ID sets
    const autoUpscaleEl = document.getElementById('tex-upscale-auto') || document.getElementById('upscale-auto');
    if (autoUpscaleEl && autoUpscaleEl.checked) {
      generateTexMaps();
    }
  };
  img.src = url;
}

// ===== Generate Maps (New UI) =====
async function generateTexMaps() {
  if (!window.texCanvas) return;

  const btn = document.getElementById('tex-btn-generate') || document.getElementById('btn-generate');
  const st = document.getElementById('tex-status') || document.getElementById('main-status-text');
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> <span>GENERATING...</span>';
  }
  if (st) st.innerHTML = '<div class="tex-loading-wrap"><div class="tex-spinner"></div><div class="tex-loading-text">Generating maps (' + window.texCanvas.width + 'x' + window.texCanvas.height + ')...</div></div>';

  await new Promise(r => setTimeout(r, 50));

  // Get generate mode from dropdown
  const genModeEl = document.getElementById('tex-gen-mode');
  const genMode = genModeEl ? genModeEl.value : 'all';

  // Generate maps based on selected mode
  generateMaps(window.texCanvas, genMode);

  // Populate map grid
  populateTexMapGrid();

  // Show maps and download sections
  const mapsSection = document.getElementById('tex-section-maps') || document.getElementById('section-maps');
  const downloadSection = document.getElementById('tex-section-download') || document.getElementById('section-download');
  const upscaleSection = document.getElementById('tex-section-upscale') || document.getElementById('section-upscale');
  if (mapsSection) mapsSection.style.display = 'block';
  if (downloadSection) downloadSection.style.display = 'block';
  if (upscaleSection) upscaleSection.style.display = 'block';

  // Auto-upscale if enabled
  const upscaleOpts = window.texUpscale ? window.texUpscale.getOpts() : null;
  if (upscaleOpts && upscaleOpts.mode !== 'off') {
    await applyTexUpscale();
  } else {
    if (st) st.textContent = '✓ Maps generated: ' + window.texCanvas.width + 'x' + window.texCanvas.height;
  }

  if (btn) {
    btn.disabled = false;
    btn.innerHTML = '<span>⚙</span> <span>GENERATE MAPS</span>';
  }
}

// ===== GPU Upscaler Init =====
async function initGPUUpscaler() {
  if (typeof GPUUpscaler !== 'undefined') {
    gpuUpscaler = new GPUUpscaler();
    await gpuUpscaler.init();
    console.log('[GPUUpscaler] Initialized with backend:', gpuUpscaler.backend);
  }
}

// ===== Toast Helper (simple implementation) =====
function showToast(message, type = 'info', duration = 4000) {
  // Try to find existing toast container or create one
  let container = document.getElementById('toast-container');
  if (!container) {
    container = document.createElement('div');
    container.id = 'toast-container';
    container.style.cssText = 'position:fixed;bottom:24px;right:24px;z-index:1000;display:flex;flex-direction:column;gap:8px;';
    document.body.appendChild(container);
  }

  const toast = document.createElement('div');
  const colors = {
    success: { border: '#00d4aa', icon: '✓' },
    error: { border: '#ef4444', icon: '✕' },
    warning: { border: '#f59e0b', icon: '⚠' },
    info: { border: '#3b82f6', icon: 'ℹ' }
  };
  const c = colors[type] || colors.info;

  toast.style.cssText = `
    display:flex;align-items:center;gap:12px;padding:14px 16px;
    background:var(--bg-card, #151d28);border:1px solid ${c.border};
    border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,0.4);
    min-width:280px;max-width:400px;animation:slideIn 300ms ease;
  `;
  toast.innerHTML = `
    <span style="font-size:16px;color:${c.border};">${c.icon}</span>
    <span style="flex:1;font-size:13px;color:var(--fg, #e8edf2);">${message}</span>
    <button onclick="this.parentElement.remove()" style="background:none;border:none;color:var(--fg-subtle, #5c6a78);cursor:pointer;padding:4px;font-size:16px;line-height:1;">✕</button>
  `;

  container.appendChild(toast);

  setTimeout(() => {
    if (toast.parentElement) toast.remove();
  }, duration);
}

// ===== Exports =====
// Make functions globally available for inline event handlers
window.TEX_MAP_KEYS = TEX_MAP_KEYS;
window.TEX_SETTINGS_CONFIG = TEX_SETTINGS_CONFIG;
window.texCanvas = texCanvas;
window.texBaseData = texBaseData;
window.texCurrentSettings = texCurrentSettings;
window.texOriginalMaps = texOriginalMaps;
window.texActiveMap = texActiveMap;
window.texSettingsOpen = texSettingsOpen;
window.texApplyTimer = texApplyTimer;
window.texOriginalName = texOriginalName;
window.texOriginalImg = texOriginalImg;
window.texOriginalUrl = texOriginalUrl;
window.pendingTexImg = pendingTexImg;
window.pendingTexUrl = pendingTexUrl;
window.texwarnActiveFor = texwarnActiveFor;
window.rgbaPackedCanvas = rgbaPackedCanvas;
window.bakedCanvases = bakedCanvases;

window.formatBytes = formatBytes;
window.clampByte = clampByte;
window.clamp01 = clamp01;
window.hexToRgb = hexToRgb;
window.rgbToHsl = rgbToHsl;
window.hslToRgb = hslToRgb;
window.boxBlurImageData = boxBlurImageData;
window.sharpenImageData = sharpenImageData;
window.makeSeamlessImageData = makeSeamlessImageData;

window.initTexSettings = initTexSettings;
window.scheduleTexApply = scheduleTexApply;
window.resetTexSettings = resetTexSettings;
window.applyTexAdjustments = applyTexAdjustments;

window.drawToCanvas = drawToCanvas;
window.putImageData = putImageData;

window.generateMaps = generateMaps;
window.selectTexPreview = selectTexPreview;
window.selectTexPreviewNew = selectTexPreviewNew;
window.renderTexSettingsPanel = renderTexSettingsPanel;
window.updateTexSetting = updateTexSetting;
window.updateTexToggle = updateTexToggle;
window.updateTexColor = updateTexColor;
window.toggleTexSettings = toggleTexSettings;

window.updateTexSourcePreview = updateTexSourcePreview;
window.resetTextureState = resetTextureState;
window.setTexStatus = setTexStatus;

window.computeUpscaleSize = computeUpscaleSize;

window.initWorkerPool = initWorkerPool;
window.getIdleWorker = getIdleWorker;
window.getMaxParallelWorkers = getMaxParallelWorkers;
window.upscaleInWorker = upscaleInWorker;
window.runTaskOnWorker = runTaskOnWorker;
window.processQueue = processQueue;
window.cancelUpscale = cancelUpscale;
window.terminateWorkerPool = terminateWorkerPool;

window.getTargetCanvasIds = getTargetCanvasIds;
window.upscaleSelectedMaps = upscaleSelectedMaps;
window.cancelTexUpscale = cancelTexUpscale;
window.ensureUpscaled = ensureUpscaled;
window.applyTexUpscale = applyTexUpscale;

window.populateTexMapGrid = populateTexMapGrid;
window.updateTexMapBadges = updateTexMapBadges;

window.downloadUpscaledMaps = downloadUpscaledMaps;
window.downloadSingleUpscaledMap = downloadSingleUpscaledMap;
window.downloadAllMapsZip = downloadAllMapsZip;
window.downloadSingleMap = downloadSingleMap;
window.downloadTextures = downloadTextures;

window.drawBakePreview = drawBakePreview;
window.previewBakeAll = previewBakeAll;

window.populateRGBASelects = populateRGBASelects;
window.generateRGBAPacked = generateRGBAPacked;
window.downloadRGBAPacked = downloadRGBAPacked;

window.createWorkingCanvas = createWorkingCanvas;
window.loadTexture = loadTexture;
window.generateTexMaps = generateTexMaps;

window.initGPUUpscaler = initGPUUpscaler;
window.showToast = showToast;

// Auto-init GPU upscaler
initGPUUpscaler();

// Auto-populate RGBA selects on DOM ready
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', populateRGBASelects);
} else {
  populateRGBASelects();
}

// Export for module usage
export {
  TEX_MAP_KEYS, TEX_SETTINGS_CONFIG,
  texCanvas, texBaseData, texCurrentSettings, texOriginalMaps, texActiveMap,
  texSettingsOpen, texOriginalName, texOriginalImg, texOriginalUrl,
  rgbaPackedCanvas, bakedCanvases,
  formatBytes, clampByte, clamp01, hexToRgb, rgbToHsl, hslToRgb,
  boxBlurImageData, sharpenImageData, makeSeamlessImageData,
  initTexSettings, scheduleTexApply, resetTexSettings, applyTexAdjustments,
  drawToCanvas, putImageData,
  generateMaps, selectTexPreview, selectTexPreviewNew, renderTexSettingsPanel,
  updateTexSetting, updateTexToggle, updateTexColor, toggleTexSettings,
  updateTexSourcePreview, resetTextureState, setTexStatus,
  computeUpscaleSize,
  initWorkerPool, getIdleWorker, getMaxParallelWorkers, upscaleInWorker,
  runTaskOnWorker, processQueue, cancelUpscale, terminateWorkerPool,
  getTargetCanvasIds, upscaleSelectedMaps, cancelTexUpscale,
  ensureUpscaled, applyTexUpscale,
  populateTexMapGrid, updateTexMapBadges,
  downloadUpscaledMaps, downloadSingleUpscaledMap, downloadAllMapsZip,
  downloadSingleMap, downloadTextures,
  drawBakePreview, previewBakeAll,
  populateRGBASelects, generateRGBAPacked, downloadRGBAPacked,
  createWorkingCanvas, loadTexture, generateTexMaps,
  initGPUUpscaler, showToast
};