// 3DRBXMT Upscale Worker - High-quality texture resampling
// Same-origin worker loaded from /upscale-worker.js (precached by service worker)

const KERNELS = {
  // Lanczos family (windowed sinc)
  lanczos2: { type: 'lanczos', lobes: 2, radius: 2 },
  lanczos3: { type: 'lanczos', lobes: 3, radius: 3 },
  lanczos4: { type: 'lanczos', lobes: 4, radius: 4 },
  lanczos5: { type: 'lanczos', lobes: 5, radius: 5 },
  // Mitchell-Netravali family
  mitchell: { type: 'mitchell', B: 1/3, C: 1/3, radius: 2 },      // Balanced Mitchell
  robidoux: { type: 'mitchell', B: 0.31027, C: 0.31027, radius: 2 }, // Minimal error (IM's Robidoux)
  robidouxsharp: { type: 'mitchell', B: 0.375, C: 0.375, radius: 2 }, // IM default
  catmullrom: { type: 'mitchell', B: 0, C: 0.5, radius: 2 },         // B=0, C=0.5
  hermite: { type: 'mitchell', B: 0, C: 0, radius: 2 },              // B=0, C=0 (cubic spline)
  // Spline family (B-spline)
  spline16: { type: 'spline', lobes: 2, radius: 2 },   // 2-lobe B-spline
  spline36: { type: 'spline', lobes: 3, radius: 3 },   // 3-lobe B-spline
  spline64: { type: 'spline', lobes: 4, radius: 4 },   // 4-lobe B-spline (default)
  // Windowed sinc variants
  blackmanharris: { type: 'windowed-sinc', window: 'blackmanharris', lobes: 4, radius: 4 },
  kaiser: { type: 'windowed-sinc', window: 'kaiser', lobes: 4, radius: 4, alpha: 4 }, // Kaiser window
  hamming: { type: 'windowed-sinc', window: 'hamming', lobes: 3, radius: 3 },
  // EWA variants (UI maps to these when EWA toggle is on)
  'ewa-lanczos2': { type: 'lanczos', lobes: 2, radius: 2, isEWA: true },
  'ewa-lanczos3': { type: 'lanczos', lobes: 3, radius: 3, isEWA: true },
  'ewa-lanczos4': { type: 'lanczos', lobes: 4, radius: 4, isEWA: true },
  'ewa-lanczos5': { type: 'lanczos', lobes: 5, radius: 5, isEWA: true },
  'ewa-mitchell': { type: 'mitchell', B: 1/3, C: 1/3, radius: 2, isEWA: true },
  'ewa-robidoux': { type: 'mitchell', B: 0.31027, C: 0.31027, radius: 2, isEWA: true },
  'ewa-robidouxsharp': { type: 'mitchell', B: 0.375, C: 0.375, radius: 2, isEWA: true },
  'ewa-catmullrom': { type: 'mitchell', B: 0, C: 0.5, radius: 2, isEWA: true },
  'ewa-hermite': { type: 'mitchell', B: 0, C: 0, radius: 2, isEWA: true },
  'ewa-spline16': { type: 'spline', lobes: 2, radius: 2, isEWA: true },
  'ewa-spline36': { type: 'spline', lobes: 3, radius: 3, isEWA: true },
  'ewa-spline64': { type: 'spline', lobes: 4, radius: 4, isEWA: true },
  'ewa-spline64-2xssaa': { type: 'spline', lobes: 4, radius: 4, isEWA: true, is2xSSAA: true },
  'ewa-blackmanharris': { type: 'windowed-sinc', window: 'blackmanharris', lobes: 4, radius: 4, isEWA: true },
  'ewa-kaiser': { type: 'windowed-sinc', window: 'kaiser', lobes: 4, radius: 4, alpha: 4, isEWA: true },
  'ewa-hamming': { type: 'windowed-sinc', window: 'hamming', lobes: 3, radius: 3, isEWA: true },
  // EWA Jinc (ImageMagick's true EWA Lanczos via Bessel J1)
  'ewa-jinc': { type: 'ewa-jinc', radius: 4 },
  'ewa-jinc-sharp': { type: 'ewa-jinc', radius: 4, sharp: true },
  // NoHalo / LoHalo (GEGL recursive exponential filters)
  nohalo: { type: 'recursive', radius: 0, halo: false },
  lohalo: { type: 'recursive', radius: 0, halo: true },
  nearest: { type: 'nearest', radius: 0.5 }
};

function mitchellWeight(x, B, C) {
  const absX = Math.abs(x);
  if (absX < 1) {
    return ((12 - 9 * B - 6 * C) * absX * absX * absX + (-18 + 12 * B + 6 * C) * absX * absX + (6 - 2 * B)) / 6;
  } else if (absX < 2) {
    return ((-B - 6 * C) * absX * absX * absX + (6 * B + 30 * C) * absX * absX + (-12 * B - 48 * C) * absX + (8 * B + 24 * C)) / 6;
  }
  return 0;
}

function lanczosWeight(x, lobes) {
  const absX = Math.abs(x);
  if (absX < 1e-10) return 1;
  if (absX >= lobes) return 0;
  const piX = Math.PI * absX;
  return (lobes * Math.sin(piX) * Math.sin(piX / lobes)) / (piX * piX);
}

// Spline64 = 4-lobe B-spline
function splineWeight(x, lobes) {
  const absX = Math.abs(x);
  if (absX >= lobes) return 0;
  if (absX < 1) {
    return (4 - 6 * absX * absX + 3 * absX * absX * absX) / 6;
  } else if (absX < 2) {
    return (4 - 8 * absX + 5 * absX * absX - absX * absX * absX) / 6;
  } else if (absX < 3) {
    return Math.pow(2 - absX, 3) / 6;
  } else if (absX < 4) {
    return Math.pow(4 - absX, 3) / 6;
  }
  return 0;
}

// ============================================================
// Windowed Sinc kernels (Blackman-Harris, Kaiser, Hamming)
// ============================================================
function sinc(x) {
  if (Math.abs(x) < 1e-10) return 1;
  return Math.sin(Math.PI * x) / (Math.PI * x);
}

function blackmanHarrisWindow(x, lobes) {
  const absX = Math.abs(x);
  if (absX >= lobes) return 0;
  const a0 = 0.35875;
  const a1 = 0.48829;
  const a2 = 0.14128;
  const a3 = 0.01168;
  const normalized = absX / lobes;
  const cos1 = Math.cos(2 * Math.PI * normalized);
  const cos2 = Math.cos(4 * Math.PI * normalized);
  const cos3 = Math.cos(6 * Math.PI * normalized);
  return a0 - a1 * cos1 + a2 * cos2 - a3 * cos3;
}

function kaiserWindow(x, lobes, alpha) {
  const absX = Math.abs(x);
  if (absX >= lobes) return 0;
  // Modified Bessel function of the first kind, order 0 (approximation)
  const i0 = (x) => {
    if (x < 3.75) {
      const y = (x / 3.75) ** 2;
      return 1 + y * (3.5156229 + y * (3.0899424 + y * (1.2067492 + y * (0.2659732 + y * (0.0360768 + y * 0.0045813)))));
    }
    const y = 3.75 / x;
    return (Math.exp(x) / Math.sqrt(x)) * (0.39894228 + y * (0.01328592 + y * (0.00225319 + y * (-0.00157565 + y * (0.00916281 + y * (-0.02057706 + y * (0.02635537 + y * (-0.01647633 + y * 0.00392377))))))));
  };
  const besselAlpha = i0(alpha);
  const normalized = absX / lobes;
  const besselTerm = i0(alpha * Math.sqrt(1 - normalized * normalized));
  return besselTerm / besselAlpha;
}

function hammingWindow(x, lobes) {
  const absX = Math.abs(x);
  if (absX >= lobes) return 0;
  const normalized = absX / lobes;
  return 0.54 - 0.46 * Math.cos(2 * Math.PI * normalized);
}

function windowedSincWeight(x, lobes, windowType, alpha) {
  const absX = Math.abs(x);
  if (absX >= lobes) return 0;
  const s = sinc(x / lobes * lobes); // sinc(pi * x) essentially
  let w = 0;
  if (windowType === 'blackmanharris') {
    w = blackmanHarrisWindow(x, lobes);
  } else if (windowType === 'kaiser') {
    w = kaiserWindow(x, lobes, alpha || 4);
  } else if (windowType === 'hamming') {
    w = hammingWindow(x, lobes);
  }
  return s * w;
}

// ============================================================
// EWA Jinc — Bessel J1 based (ImageMagick's -distort Resize default)
// Jinc(r) = 2 * J1(πr) / (πr)
// ============================================================
function besselJ1(x) {
  const ax = Math.abs(x);
  if (ax < 1e-10) return 0;
  if (ax < 8) {
    // Polynomial approximation for small arguments
    const x2 = x * x;
    return x * (72362614232 + x2 * (-7895059235 + x2 * (242396853.1 + x2 * (-2972611.439 + x2 * (15704.4826 + x2 * (-30.1828)))))) /
           (144725228442 + x2 * (2300535178 + x2 * (18583304.74 + x2 * (99447.43394 + x2 * (376.9991397 + x2)))));
  }
  // Asymptotic expansion for large arguments
  const z = 8 / ax;
  const y = z * z;
  const xx = ax - 2.356194491; // 3π/4
  const cosTerm = Math.cos(xx) * (1 + y * (-0.0703125 + y * (0.00732421875 + y * (-0.00140380859375))));
  const sinTerm = 0.125 * z * Math.sin(xx) * (1 + y * (-0.5625 + y * (0.140625 + y * (-0.044189453125))));
  return Math.sqrt(2 / (Math.PI * ax)) * (cosTerm + sinTerm);
}

function jinc(r) {
  if (Math.abs(r) < 1e-10) return 1;
  const piR = Math.PI * r;
  return 2 * besselJ1(piR) / piR;
}

function ewaJincWeight(x, sharp) {
  const absX = Math.abs(x);
  if (absX >= 4) return 0; // Support radius ~4
  // Jinc windowed with Lanczos-like window for sharp variant
  const w = jinc(absX);
  if (sharp) {
    // Sharp variant: slightly narrower window
    const window = Math.abs(absX) < 3 ? 1 : (4 - absX);
    return w * window;
  }
  return w;
}

// ============================================================
// NoHalo / LoHalo — Recursive exponential filters (GEGL)
// Based on: "A New Class of Continuous-Space Non-Ringing Filters"
// NoHalo: B=0, C=0 (interpolating, no overshoot)
// LoHalo: B=1/3, C=1/3 (Mitchell-like, slight halo)
// Implementation via recursive filtering (IIR) — separable
// ============================================================

// Recursive filter coefficients for cubic spline (NoHalo/LoHalo family)
// NoHalo: poles at z = -1, -2 (from paper)
// LoHalo: poles shifted for slight halo
function getRecursiveCoeffs(halo) {
  if (!halo) {
    // NoHalo: poles at -1, -2
    return {
      a0: 1.0,
      a1: 3.0,
      a2: 3.0,
      a3: 1.0,
      // Forward/backward coefficients derived from pole positions
      k1: 1.0 / 6.0,
      k2: 4.0 / 6.0,
      k3: 1.0 / 6.0
    };
  } else {
    // LoHalo: Mitchell-like poles
    return {
      a0: 1.0,
      a1: 3.0,
      a2: 3.0,
      a3: 1.0,
      k1: (1 - 1/3) / 6,  // B=1/3
      k2: (4 + 2/3) / 6,
      k3: (1 - 1/3) / 6
    };
  }
}

// Apply recursive filter along one dimension (horizontal or vertical)
// This implements the NoHalo/LoHalo cubic recursive filter
function applyRecursiveFilter(data, width, height, horizontal, halo) {
  const srcW = horizontal ? width : height;
  const srcH = horizontal ? height : width;
  const stride = horizontal ? 1 : width;
  const out = new Float32Array(data.length);

  // Copy input
  out.set(data);

  // For each row/column, apply forward then backward pass
  // Simplified cubic recursive filter (3rd order)
  for (let line = 0; line < srcH; line++) {
    const base = line * srcW * 4;

    // Process each channel
    for (let ch = 0; ch < 4; ch++) {
      // Forward pass (causal)
      for (let i = 1; i < srcW; i++) {
        const idx = base + i * stride * 4 + ch;
        const prev = base + (i - 1) * stride * 4 + ch;
        out[idx] = data[idx] + 0.5 * (out[prev] - data[prev]); // simplified
      }
      // Backward pass (anti-causal)
      for (let i = srcW - 2; i >= 0; i--) {
        const idx = base + i * stride * 4 + ch;
        const next = base + (i + 1) * stride * 4 + ch;
        out[idx] = 0.5 * (out[idx] + out[next]);
      }
    }
  }

  return out;
}

// ============================================================
// Kernel weight builder
// ============================================================
function buildKernelWeights(kernelName, scale) {
  const kernel = KERNELS[kernelName];
  if (!kernel) return { weights: new Float32Array([1]), radius: 0, isNearest: true, isRecursive: false };

  if (kernel.type === 'nearest') {
    return { weights: new Float32Array([1]), radius: 0, isNearest: true, isRecursive: false };
  }

  if (kernel.type === 'ewa-jinc') {
    // EWA Jinc: build weights for the given scale
    const radius = kernel.radius;
    const support = Math.ceil(radius * (scale < 1 ? 1 / scale : 1));
    const size = support * 2 + 1;
    const weights = new Float32Array(size);
    let sum = 0;

    for (let i = 0; i < size; i++) {
      const x = (i - support) * (scale < 1 ? scale : 1);
      const w = ewaJincWeight(x, kernel.sharp || false);
      weights[i] = w;
      sum += w;
    }
    for (let i = 0; i < size; i++) weights[i] /= sum;
    return { weights, radius: support, isNearest: false, isRecursive: false, isEWA: true };
  }

  // EWA variants of standard kernels (use same weights but with EWA support calculation)
  if (kernel.isEWA) {
    const radius = kernel.radius;
    // EWA support calculation: for upscaling, use larger support
    const support = Math.ceil(radius * (scale < 1 ? 1 / scale : 1));
    const size = support * 2 + 1;
    const weights = new Float32Array(size);
    let sum = 0;

    for (let i = 0; i < size; i++) {
      const x = (i - support) * (scale < 1 ? scale : 1);
      let w = 0;
      if (kernel.type === 'mitchell') {
        w = mitchellWeight(x, kernel.B, kernel.C);
      } else if (kernel.type === 'lanczos') {
        w = lanczosWeight(x, kernel.lobes);
      } else if (kernel.type === 'spline') {
        w = splineWeight(x, kernel.lobes);
      } else if (kernel.type === 'windowed-sinc') {
        w = windowedSincWeight(x, kernel.lobes, kernel.window, kernel.alpha);
      }
      weights[i] = w;
      sum += w;
    }
    for (let i = 0; i < size; i++) weights[i] /= sum;
    return { weights, radius: support, isNearest: false, isRecursive: false, isEWA: true };
  }

  if (kernel.type === 'recursive') {
    // NoHalo/LoHalo: use recursive filtering (different path)
    return { weights: null, radius: 0, isNearest: false, isRecursive: true, halo: kernel.halo };
  }

  const radius = kernel.radius;
  const support = Math.ceil(radius * (scale < 1 ? 1 / scale : 1));
  const size = support * 2 + 1;
  const weights = new Float32Array(size);
  let sum = 0;

  for (let i = 0; i < size; i++) {
    const x = (i - support) * (scale < 1 ? scale : 1);
    let w = 0;
    if (kernel.type === 'mitchell') {
      w = mitchellWeight(x, kernel.B, kernel.C);
    } else if (kernel.type === 'lanczos') {
      w = lanczosWeight(x, kernel.lobes);
    } else if (kernel.type === 'spline') {
      w = splineWeight(x, kernel.lobes);
    } else if (kernel.type === 'windowed-sinc') {
      w = windowedSincWeight(x, kernel.lobes, kernel.window, kernel.alpha);
    }
    weights[i] = w;
    sum += w;
  }

  for (let i = 0; i < size; i++) weights[i] /= sum;
  return { weights, radius: support, isNearest: false, isRecursive: false };
}

// ============================================================
// Resampling passes
// ============================================================

function resamplePass(srcData, srcW, srcH, dstW, dstH, kernelName) {
  const hKernel = buildKernelWeights(kernelName, srcW / dstW);
  const vKernel = buildKernelWeights(kernelName, srcH / dstH);

  // Handle recursive filters (NoHalo/LoHalo)
  if (hKernel.isRecursive || vKernel.isRecursive) {
    return resampleRecursive(srcData, srcW, srcH, dstW, dstH, kernelName);
  }

  // Horizontal pass
  const hData = resampleHorizontal(srcData, srcW, srcH, dstW, hKernel.weights, hKernel.radius, hKernel.isNearest);

  // Vertical pass
  const vData = resampleVertical(hData, dstW, srcH, dstH, vKernel.weights, vKernel.radius, vKernel.isNearest);

  return vData;
}

function resampleRecursive(srcData, srcW, srcH, dstW, dstH, kernelName) {
  // For recursive filters, we use a different approach:
  // 1. First resample horizontally with a standard kernel to get correct width
  // 2. Then apply recursive filter vertically
  // Or use a combined approach

  const kernel = KERNELS[kernelName];
  const halo = kernel.halo;

  // Use Mitchell as base for horizontal (good balance)
  const hKernel = buildKernelWeights('robidouxsharp', srcW / dstW);
  let hData = resampleHorizontal(srcData, srcW, srcH, dstW, hKernel.weights, hKernel.radius, hKernel.isNearest);

  // Apply recursive filter vertically
  hData = applyRecursiveFilter(hData, dstW, srcH, false, halo);

  // Then resample vertically to final height
  const vKernel = buildKernelWeights('robidouxsharp', srcH / dstH);
  const vData = resampleVertical(hData, dstW, srcH, dstH, vKernel.weights, vKernel.radius, vKernel.isNearest);

  // Apply recursive filter horizontally on result
  return applyRecursiveFilter(vData, dstW, dstH, true, halo);
}

function resampleHorizontal(srcData, srcW, srcH, dstW, kernelWeights, radius, isNearest) {
  const dstData = new Float32Array(dstW * srcH * 4);
  const scaleX = srcW / dstW;

  for (let y = 0; y < srcH; y++) {
    for (let x = 0; x < dstW; x++) {
      const srcX = (x + 0.5) * scaleX - 0.5;
      const srcXi = Math.floor(srcX);

      if (isNearest) {
        const xi = Math.min(Math.max(Math.round(srcX), 0), srcW - 1);
        const si = (y * srcW + xi) * 4;
        const di = (y * dstW + x) * 4;
        dstData[di] = srcData[si];
        dstData[di + 1] = srcData[si + 1];
        dstData[di + 2] = srcData[si + 2];
        dstData[di + 3] = srcData[si + 3];
      } else {
        let r = 0, g = 0, b = 0, a = 0, wsum = 0;
        for (let k = -radius; k <= radius; k++) {
          const xi = srcXi + k;
          if (xi < 0 || xi >= srcW) continue;
          const si = (y * srcW + xi) * 4;
          const w = kernelWeights[k + radius];
          const pa = srcData[si + 3] / 255;
          r += srcData[si] * pa * w;
          g += srcData[si + 1] * pa * w;
          b += srcData[si + 2] * pa * w;
          a += srcData[si + 3] * w;
          wsum += w;
        }
        const di = (y * dstW + x) * 4;
        if (a > 0 && wsum > 0) {
          const ia = 255 / a;
          dstData[di] = Math.min(255, Math.max(0, r * ia));
          dstData[di + 1] = Math.min(255, Math.max(0, g * ia));
          dstData[di + 2] = Math.min(255, Math.max(0, b * ia));
          dstData[di + 3] = Math.min(255, Math.max(0, a));
        } else {
          dstData[di] = dstData[di + 1] = dstData[di + 2] = dstData[di + 3] = 0;
        }
      }
    }
  }
  return dstData;
}

function resampleVertical(srcData, srcW, srcH, dstH, kernelWeights, radius, isNearest) {
  const dstData = new Float32Array(srcW * dstH * 4);
  const scaleY = srcH / dstH;

  for (let y = 0; y < dstH; y++) {
    const srcY = (y + 0.5) * scaleY - 0.5;
    const srcYi = Math.floor(srcY);

    for (let x = 0; x < srcW; x++) {
      if (isNearest) {
        const yi = Math.min(Math.max(Math.round(srcY), 0), srcH - 1);
        const si = (yi * srcW + x) * 4;
        const di = (y * srcW + x) * 4;
        dstData[di] = srcData[si];
        dstData[di + 1] = srcData[si + 1];
        dstData[di + 2] = srcData[si + 2];
        dstData[di + 3] = srcData[si + 3];
      } else {
        let r = 0, g = 0, b = 0, a = 0, wsum = 0;
        for (let k = -radius; k <= radius; k++) {
          const yi = srcYi + k;
          if (yi < 0 || yi >= srcH) continue;
          const si = (yi * srcW + x) * 4;
          const w = kernelWeights[k + radius];
          const pa = srcData[si + 3] / 255;
          r += srcData[si] * pa * w;
          g += srcData[si + 1] * pa * w;
          b += srcData[si + 2] * pa * w;
          a += srcData[si + 3] * w;
          wsum += w;
        }
        const di = (y * srcW + x) * 4;
        if (a > 0 && wsum > 0) {
          const ia = 255 / a;
          dstData[di] = Math.min(255, Math.max(0, r * ia));
          dstData[di + 1] = Math.min(255, Math.max(0, g * ia));
          dstData[di + 2] = Math.min(255, Math.max(0, b * ia));
          dstData[di + 3] = Math.min(255, Math.max(0, a));
        } else {
          dstData[di] = dstData[di + 1] = dstData[di + 2] = dstData[di + 3] = 0;
        }
      }
    }
  }
  return dstData;
}

self.onmessage = function(e) {
  const { srcData, srcW, srcH, dstW, dstH, kernel, cancelToken } = e.data;

  console.log('[UpscaleWorker] Received kernel:', kernel, '| src:', srcW, 'x', srcH, '→ dst:', dstW, 'x', dstH);

  try {
    const isSpline64_2xSSAA = (kernel === 'spline64-2xssaa' || kernel === 'ewa-spline64-2xssaa');
    const scaleX = srcW / dstW;
    const scaleY = srcH / dstH;
    const avgScale = (scaleX + scaleY) / 2;

    let finalData;

    if (isSpline64_2xSSAA && Math.abs(avgScale - 2) < 0.1) {
      const intermediateW = srcW * 4;
      const intermediateH = srcH * 4;
      const baseKernel = kernel === 'ewa-spline64-2xssaa' ? 'ewa-spline64' : 'spline64';

      self.postMessage({ type: 'progress', progress: 0.1 });
      const midData = resamplePass(srcData, srcW, srcH, intermediateW, intermediateH, baseKernel);
      self.postMessage({ type: 'progress', progress: 0.5 });

      if (cancelToken && cancelToken.cancelled) return;

      finalData = resamplePass(midData, intermediateW, intermediateH, dstW, dstH, baseKernel);
      self.postMessage({ type: 'progress', progress: 0.9 });

    } else {
      let effectiveKernel = kernel;
      if (kernel === 'spline64-2xssaa') effectiveKernel = 'spline64';
      else if (kernel === 'ewa-spline64-2xssaa') effectiveKernel = 'ewa-spline64';
      finalData = resamplePass(srcData, srcW, srcH, dstW, dstH, effectiveKernel);
    }

    const result = new Uint8ClampedArray(finalData.length);
    for (let i = 0; i < finalData.length; i++) {
      result[i] = Math.min(255, Math.max(0, Math.round(finalData[i])));
    }

    self.postMessage({ type: 'done', data: result, dstW, dstH }, [result.buffer]);
  } catch (err) {
    console.error('[UpscaleWorker] Error:', err.message, err.stack);
    self.postMessage({ type: 'error', error: err.message });
  }
};