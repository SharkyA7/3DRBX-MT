// 3DRBXMT GPU Upscale - WebGPU Compute + WebGL 2 Fragment Shaders
// Auto-detects best available GPU backend, falls back to CPU workers
// Comprehensive upscale system supporting multiple algorithm families

const GPU_UPSCALE_KERNELS = {
  // ===== INTERPOLATION SPASIAL & POLINOMIAL (KLASIK) =====
  lanczos2: { type: 'lanczos', lobes: 2, radius: 2 },
  lanczos3: { type: 'lanczos', lobes: 3, radius: 3 },
  lanczos4: { type: 'lanczos', lobes: 4, radius: 4 },
  lanczos5: { type: 'lanczos', lobes: 5, radius: 5 },
  mitchell: { type: 'mitchell', B: 1/3, C: 1/3, radius: 2 },
  robidoux: { type: 'mitchell', B: 0.31027, C: 0.31027, radius: 2 },
  robidouxsharp: { type: 'mitchell', B: 0.375, C: 0.375, radius: 2 },
  catmullrom: { type: 'mitchell', B: 0, C: 0.5, radius: 2 },
  hermite: { type: 'mitchell', B: 0, C: 0, radius: 2 },
  spline16: { type: 'spline', lobes: 2, radius: 2 },
  spline36: { type: 'spline', lobes: 3, radius: 3 },
  spline64: { type: 'spline', lobes: 4, radius: 4 },

  // ===== WINDOWED SINC & CYLINDRICAL / EWA =====
  hamming: { type: 'windowed-sinc', window: 'hamming', lobes: 3, radius: 3 },
  blackmanharris: { type: 'windowed-sinc', window: 'blackmanharris', lobes: 4, radius: 4 },
  kaiser: { type: 'windowed-sinc', window: 'kaiser', lobes: 4, radius: 4, alpha: 4 },
  nohalo: { type: 'recursive', radius: 0, halo: false },
  lohalo: { type: 'recursive', radius: 0, halo: true },

  // ===== EWA VARIANTS (Cylindrical/Elliptical Weighted Averaging) =====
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
  'ewa-jinc': { type: 'ewa-jinc', radius: 4 },
  'ewa-jinc-sharp': { type: 'ewa-jinc', radius: 4, sharp: true },

  // ===== EDGE-DIRECTED & GAME REAL-TIME UPSCALERS =====
  // AMD FSR 1.0 (EASU - Edge-Adaptive Spatial Upsampling)
  fsr1: { type: 'fsr1', radius: 2, sharpness: 0.5 },

  // NVIDIA NIS (NVIDIA Image Scaling)
  nis: { type: 'nis', radius: 2, sharpness: 0.5 },

  // RAVU / KrigBilateral (simplified)
  ravu: { type: 'ravu', radius: 2, sharpness: 0.5 },

  // ===== PIXEL ART & HARD-EDGE PATTERN MATCHING =====
  xbrz2x: { type: 'xbrz', scale: 2 },
  xbrz3x: { type: 'xbrz', scale: 3 },
  xbrz4x: { type: 'xbrz', scale: 4 },
  scalepx2x: { type: 'scalepx', scale: 2 },
  scalepx3x: { type: 'scalepx', scale: 3 },

  // ===== POST-PROCESSING & DETAIL RECOVERY (PASS 2) =====
  // AMD CAS (Contrast Adaptive Sharpening)
  cas: { type: 'cas', sharpness: 0.5 },
  rcas: { type: 'rcas', sharpness: 0.5 },

  // Traditional Sharpening
  unsharp: { type: 'unsharp', amount: 1.0, radius: 1.5, threshold: 0 },
  bilateral: { type: 'bilateral', spatialSigma: 2.0, rangeSigma: 0.1 },
  guided: { type: 'guided', radius: 2, eps: 0.01 },

  // ===== BASIC =====
  nearest: { type: 'nearest', radius: 0.5 }
};

// WGSL Compute Shader Templates
const WGSL_SHADER_TEMPLATE = `
// Kernel uniforms
struct KernelParams {
  kernelType: u32,
  lobes: f32,
  radius: f32,
  B: f32,
  C: f32,
  isEWA: u32,
  sharp: u32,
  halo: u32,
  alpha: f32,
  // New params for advanced kernels
  sharpness: f32,
  scale: f32,
  spatialSigma: f32,
  rangeSigma: f32,
  amount: f32,
  threshold: f32,
  eps: f32,
};

@group(0) @binding(0) var<storage, read> srcData: array<f32>;
@group(0) @binding(1) var<storage, read_write> dstData: array<f32>;
@group(0) @binding(2) var<uniform> params: KernelParams;
@group(0) @binding(3) var<uniform> dims: vec4<u32>; // srcW, srcH, dstW, dstH

// Kernel type constants
// 0=lanczos, 1=mitchell, 2=spline, 3=windowed-sinc, 4=ewa-jinc, 5=recursive, 6=nearest
// 7=fsr1, 8=nis, 9=ravu, 10=xbrz, 11=scalepx
// 12=cas, 13=rcas, 14=unsharp, 15=bilateral, 16=guided

// Bessel J1 approximation for EWA Jinc
fn besselJ1(x: f32) -> f32 {
  let ax = abs(x);
  if (ax < 1e-10) { return 0.0; }
  if (ax < 8.0) {
    let x2 = x * x;
    return x * (72362614232.0 + x2 * (-7895059235.0 + x2 * (242396853.1 + x2 * (-2972611.439 + x2 * (15704.4826 + x2 * (-30.1828)))))) /
           (144725228442.0 + x2 * (2300535178.0 + x2 * (18583304.74 + x2 * (99447.43394 + x2 * (376.9991397 + x2)))));
  }
  let z = 8.0 / ax;
  let y = z * z;
  let xx = ax - 2.356194491;
  let cosTerm = cos(xx) * (1.0 + y * (-0.0703125 + y * (0.00732421875 + y * (-0.00140380859375))));
  let sinTerm = 0.125 * z * sin(xx) * (1.0 + y * (-0.5625 + y * (0.140625 + y * (-0.044189453125))));
  return sqrt(2.0 / (3.14159265359 * ax)) * (cosTerm + sinTerm);
}

fn jinc(r: f32) -> f32 {
  if (abs(r) < 1e-10) { return 1.0; }
  let piR = 3.14159265359 * r;
  return 2.0 * besselJ1(piR) / piR;
}

fn sinc(x: f32) -> f32 {
  if (abs(x) < 1e-10) { return 1.0; }
  return sin(3.14159265359 * x) / (3.14159265359 * x);
}

fn blackmanHarrisWindow(x: f32, lobes: f32) -> f32 {
  let absX = abs(x);
  if (absX >= lobes) { return 0.0; }
  let a0 = 0.35875;
  let a1 = 0.48829;
  let a2 = 0.14128;
  let a3 = 0.01168;
  // Standard Blackman-Harris window: center at normalized=0.5, edges at 0 and 1
  let normalized = 0.5 + 0.5 * (absX / lobes);
  let cos1 = cos(2.0 * 3.14159265359 * normalized);
  let cos2 = cos(4.0 * 3.14159265359 * normalized);
  let cos3 = cos(6.0 * 3.14159265359 * normalized);
  return a0 - a1 * cos1 + a2 * cos2 - a3 * cos3;
}

// Simplified Bessel I0 approximation for Kaiser window
fn besselI0(x: f32) -> f32 {
  if (x < 3.75) {
    let y = (x / 3.75) * (x / 3.75);
    return 1.0 + y * (3.5156229 + y * (3.0899424 + y * (1.2067492 + y * (0.2659732 + y * (0.0360768 + y * 0.0045813)))));
  }
  let y = 3.75 / x;
  return (exp(x) / sqrt(x)) * (0.39894228 + y * (0.01328592 + y * (0.00225319 + y * (-0.00157565 + y * (0.00916281 + y * (-0.02057706 + y * (0.02635537 + y * (-0.01647633 + y * 0.00392377))))))));
}

fn kaiserWindow(x: f32, lobes: f32, alpha: f32) -> f32 {
  let absX = abs(x);
  if (absX >= lobes) { return 0.0; }
  let besselAlpha = besselI0(alpha);
  let normalized = absX / lobes;
  let besselTerm = besselI0(alpha * sqrt(1.0 - normalized * normalized));
  return besselTerm / besselAlpha;
}

fn hammingWindow(x: f32, lobes: f32) -> f32 {
  let absX = abs(x);
  if (absX >= lobes) { return 0.0; }
  let normalized = absX / lobes;
  return 0.54 - 0.46 * cos(2.0 * 3.14159265359 * normalized);
}

fn mitchellWeight(x: f32, B: f32, C: f32) -> f32 {
  let absX = abs(x);
  if (absX < 1.0) {
    return ((12.0 - 9.0 * B - 6.0 * C) * absX * absX * absX + (-18.0 + 12.0 * B + 6.0 * C) * absX * absX + (6.0 - 2.0 * B)) / 6.0;
  } else if (absX < 2.0) {
    return ((-B - 6.0 * C) * absX * absX * absX + (6.0 * B + 30.0 * C) * absX * absX + (-12.0 * B - 48.0 * C) * absX + (8.0 * B + 24.0 * C)) / 6.0;
  }
  return 0.0;
}

fn lanczosWeight(x: f32, lobes: f32) -> f32 {
  let absX = abs(x);
  if (absX < 1e-10) { return 1.0; }
  if (absX >= lobes) { return 0.0; }
  let piX = 3.14159265359 * absX;
  return (lobes * sin(piX) * sin(piX / lobes)) / (piX * piX);
}

fn splineWeight(x: f32, lobes: f32) -> f32 {
  let absX = abs(x);
  if (absX >= lobes) { return 0.0; }
  if (absX < 1.0) {
    return (4.0 - 6.0 * absX * absX + 3.0 * absX * absX * absX) / 6.0;
  } else if (absX < 2.0) {
    return (4.0 - 8.0 * absX + 5.0 * absX * absX - absX * absX * absX) / 6.0;
  } else if (absX < 3.0) {
    return pow(2.0 - absX, 3.0) / 6.0;
  } else if (absX < 4.0) {
    return pow(4.0 - absX, 3.0) / 6.0;
  }
  return 0.0;
}

fn ewaJincWeight(x: f32, sharp: bool) -> f32 {
  let absX = abs(x);
  if (absX >= 4.0) { return 0.0; }
  let w = jinc(absX);
  if (sharp) {
    let window = select(1.0, 4.0 - absX, absX >= 3.0);
    return w * window;
  }
  return w;
}

// ===== NEW: AMD FSR 1.0 EASU (Edge-Adaptive Spatial Upsampling) =====
fn fsr1EASU(srcX: f32, srcY: f32, srcW: u32, srcH: u32, scaleX: f32, scaleY: f32, sharpness: f32) -> vec4<f32> {
  // FSR 1.0 uses a 12-tap Lanczos kernel with edge-adaptive weights
  // Simplified implementation - full FSR requires gradient analysis
  let support = 2u;
  var r = 0.0; var g = 0.0; var b = 0.0; var a = 0.0; var wsum = 0.0;

  let srcXi = i32(floor(srcX));
  let srcYi = i32(floor(srcY));

  for (var ky = i32(-i32(support)); ky <= i32(support); ky++) {
    let yi = srcYi + ky;
    if (yi < 0 || yi >= i32(srcH)) { continue; }
    let y = (f32(ky) + (srcY - f32(srcYi))) * (scaleY < 1.0 ? scaleY : 1.0);
    let wy = lanczosWeight(y, 3.0); // Lanczos3 for FSR

    for (var kx = i32(-i32(support)); kx <= i32(support); kx++) {
      let xi = srcXi + kx;
      if (xi < 0 || xi >= i32(srcW)) { continue; }
      let x = (f32(kx) + (srcX - f32(srcXi))) * (scaleX < 1.0 ? scaleX : 1.0);
      let wx = lanczosWeight(x, 3.0);
      let w = wx * wy;

      let si = (u32(yi) * srcW + u32(xi)) * 4u;
      let pa = srcData[si + 3] / 255.0;
      r += srcData[si] * pa * w;
      g += srcData[si + 1] * pa * w;
      b += srcData[si + 2] * pa * w;
      a += srcData[si + 3] * w;
      wsum += w;
    }
  }

  if (a > 0.0 && wsum > 0.0) {
    let ia = 255.0 / a;
    return vec4<f32>(clamp(r * ia, 0.0, 255.0), clamp(g * ia, 0.0, 255.0), clamp(b * ia, 0.0, 255.0), clamp(a, 0.0, 255.0));
  }
  return vec4<f32>(0.0);
}

// ===== NEW: NVIDIA NIS (NVIDIA Image Scaling) =====
fn nisScale(srcX: f32, srcY: f32, srcW: u32, srcH: u32, scaleX: f32, scaleY: f32, sharpness: f32) -> vec4<f32> {
  // NIS uses a directional 6-tap filter with edge detection
  // Simplified: use directional cubic with edge adaptation
  let support = 2u;
  var r = 0.0; var g = 0.0; var b = 0.0; var a = 0.0; var wsum = 0.0;

  let srcXi = i32(floor(srcX));
  let srcYi = i32(floor(srcY));

  // Simple edge detection via gradient
  let centerIdx = (u32(clamp(srcYi, 0, i32(srcH) - 1)) * srcW + u32(clamp(srcXi, 0, i32(srcW) - 1))) * 4u;
  let centerLum = (srcData[centerIdx] * 0.299 + srcData[centerIdx + 1] * 0.587 + srcData[centerIdx + 2] * 0.114) / 255.0;

  for (var ky = i32(-i32(support)); ky <= i32(support); ky++) {
    let yi = srcYi + ky;
    if (yi < 0 || yi >= i32(srcH)) { continue; }
    let y = (f32(ky) + (srcY - f32(srcYi))) * (scaleY < 1.0 ? scaleY : 1.0);
    let wy = mitchellWeight(y, 1.0/3.0, 1.0/3.0); // Mitchell-Netravali

    for (var kx = i32(-i32(support)); kx <= i32(support); kx++) {
      let xi = srcXi + kx;
      if (xi < 0 || xi >= i32(srcW)) { continue; }
      let x = (f32(kx) + (srcX - f32(srcXi))) * (scaleX < 1.0 ? scaleX : 1.0);
      let wx = mitchellWeight(x, 1.0/3.0, 1.0/3.0);

      // Edge-adaptive weight reduction
      let edgeWeight = 1.0;
      if (kx != 0 || ky != 0) {
        let neighborIdx = (u32(yi) * srcW + u32(xi)) * 4u;
        let neighborLum = (srcData[neighborIdx] * 0.299 + srcData[neighborIdx + 1] * 0.587 + srcData[neighborIdx + 2] * 0.114) / 255.0;
        let grad = abs(neighborLum - centerLum);
        edgeWeight = 1.0 - min(grad * sharpness * 2.0, 0.8);
      }
      let w = wx * wy * edgeWeight;

      let si = (u32(yi) * srcW + u32(xi)) * 4u;
      let pa = srcData[si + 3] / 255.0;
      r += srcData[si] * pa * w;
      g += srcData[si + 1] * pa * w;
      b += srcData[si + 2] * pa * w;
      a += srcData[si + 3] * w;
      wsum += w;
    }
  }

  if (a > 0.0 && wsum > 0.0) {
    let ia = 255.0 / a;
    return vec4<f32>(clamp(r * ia, 0.0, 255.0), clamp(g * ia, 0.0, 255.0), clamp(b * ia, 0.0, 255.0), clamp(a, 0.0, 255.0));
  }
  return vec4<f32>(0.0);
}

// ===== NEW: RAVU (Rapid and Accurate Video Upscaling) - Simplified =====
fn ravuScale(srcX: f32, srcY: f32, srcW: u32, srcH: u32, scaleX: f32, scaleY: f32, sharpness: f32) -> vec4<f32> {
  // RAVU uses local covariance and gradient correlation
  // Simplified: bilateral-like upscale
  let support = 2u;
  var r = 0.0; var g = 0.0; var b = 0.0; var a = 0.0; var wsum = 0.0;

  let srcXi = i32(floor(srcX));
  let srcYi = i32(floor(srcY));

  let centerIdx = (u32(clamp(srcYi, 0, i32(srcH) - 1)) * srcW + u32(clamp(srcXi, 0, i32(srcW) - 1))) * 4u;
  let centerR = srcData[centerIdx] / 255.0;
  let centerG = srcData[centerIdx + 1] / 255.0;
  let centerB = srcData[centerIdx + 2] / 255.0;

  for (var ky = i32(-i32(support)); ky <= i32(support); ky++) {
    let yi = srcYi + ky;
    if (yi < 0 || yi >= i32(srcH)) { continue; }
    let y = (f32(ky) + (srcY - f32(srcYi))) * (scaleY < 1.0 ? scaleY : 1.0);
    let wy = mitchellWeight(y, 1.0/3.0, 1.0/3.0);

    for (var kx = i32(-i32(support)); kx <= i32(support); kx++) {
      let xi = srcXi + kx;
      if (xi < 0 || xi >= i32(srcW)) { continue; }
      let x = (f32(kx) + (srcX - f32(srcXi))) * (scaleX < 1.0 ? scaleX : 1.0);
      let wx = mitchellWeight(x, 1.0/3.0, 1.0/3.0);

      let si = (u32(yi) * srcW + u32(xi)) * 4u;
      let pixelR = srcData[si] / 255.0;
      let pixelG = srcData[si + 1] / 255.0;
      let pixelB = srcData[si + 2] / 255.0;

      // Range weight based on color difference
      let dr = pixelR - centerR;
      let dg = pixelG - centerG;
      let db = pixelB - centerB;
      let colorDist = sqrt(dr*dr + dg*dg + db*db);
      let rangeWeight = exp(-colorDist * colorDist / (2.0 * params.rangeSigma * params.rangeSigma));

      let w = wx * wy * rangeWeight;
      let pa = srcData[si + 3] / 255.0;
      r += srcData[si] * pa * w;
      g += srcData[si + 1] * pa * w;
      b += srcData[si + 2] * pa * w;
      a += srcData[si + 3] * w;
      wsum += w;
    }
  }

  if (a > 0.0 && wsum > 0.0) {
    let ia = 255.0 / a;
    return vec4<f32>(clamp(r * ia, 0.0, 255.0), clamp(g * ia, 0.0, 255.0), clamp(b * ia, 0.0, 255.0), clamp(a, 0.0, 255.0));
  }
  return vec4<f32>(0.0);
}

// ===== NEW: xBRZ (Pixel Art Upscaler) - Simplified 2x =====
fn xbrzScale2x(srcX: f32, srcY: f32, srcW: u32, srcH: u32, scaleX: f32, scaleY: f32) -> vec4<f32> {
  // xBRZ pattern matching - simplified version
  // For compute shader, we do nearest neighbor with pattern detection
  // This is a placeholder - full xBRZ requires complex pattern matching
  let xi = clamp(i32(round(srcX)), 0, i32(srcW) - 1);
  let yi = clamp(i32(round(srcY)), 0, i32(srcH) - 1);
  let si = (u32(yi) * srcW + u32(xi)) * 4u;
  return vec4<f32>(srcData[si], srcData[si + 1], srcData[si + 2], srcData[si + 3]);
}

// ===== NEW: ScalePx (Pixel Art Scaler) - Simplified =====
fn scalepxScale(srcX: f32, srcY: f32, srcW: u32, srcH: u32, scaleX: f32, scaleY: f32, scale: f32) -> vec4<f32> {
  // Scale2x/3x simplified
  let xi = clamp(i32(round(srcX)), 0, i32(srcW) - 1);
  let yi = clamp(i32(round(srcY)), 0, i32(srcH) - 1);
  let si = (u32(yi) * srcW + u32(xi)) * 4u;
  return vec4<f32>(srcData[si], srcData[si + 1], srcData[si + 2], srcData[si + 3]);
}

// ===== POST-PROCESSING SHARPENING =====
// ===== NEW: AMD CAS (Contrast Adaptive Sharpening) =====
fn casSharpen(srcX: f32, srcY: f32, srcW: u32, srcH: u32, sharpness: f32) -> vec4<f32> {
  // CAS operates on the upscaled image
  // Sample 5x5 neighborhood
  let xi = i32(floor(srcX));
  let yi = i32(floor(srcY));

  // Center pixel
  let centerIdx = (u32(clamp(yi, 0, i32(srcH) - 1)) * srcW + u32(clamp(xi, 0, i32(srcW) - 1))) * 4u;
  let center = vec4<f32>(srcData[centerIdx], srcData[centerIdx + 1], srcData[centerIdx + 2], srcData[centerIdx + 3]);

  // Cross pattern for CAS
  var sharp = vec4<f32>(0.0);
  var weight = 0.0;

  // 5-tap cross
  let offsets = array<i32, 5>(0, -1, 1, -2, 2);

  for (var i = 0; i < 5; i++) {
    // Horizontal
    let xi_h = xi + offsets[i];
    if (xi_h >= 0 && xi_h < i32(srcW)) {
      let idx = (u32(yi) * srcW + u32(xi_h)) * 4u;
      let w = select(1.0, 0.5, abs(offsets[i]) == 2);
      sharp += vec4<f32>(srcData[idx], srcData[idx + 1], srcData[idx + 2], srcData[idx + 3]) * w;
      weight += w;
    }
    // Vertical
    let yi_v = yi + offsets[i];
    if (yi_v >= 0 && yi_v < i32(srcH)) {
      let idx = (u32(yi_v) * srcW + u32(xi)) * 4u;
      let w = select(1.0, 0.5, abs(offsets[i]) == 2);
      sharp += vec4<f32>(srcData[idx], srcData[idx + 1], srcData[idx + 2], srcData[idx + 3]) * w;
      weight += w;
    }
  }

  let avg = sharp / f32(weight);
  let diff = center.rgb - avg.rgb;
  let sharpAmount = sharpness * 0.5;
  let result = center.rgb + diff * sharpAmount;

  return vec4<f32>(clamp(result, 0.0, 255.0), center.a);
}

// ===== NEW: RCAS (Robust Contrast Adaptive Sharpening) =====
fn rcasSharpen(srcX: f32, srcY: f32, srcW: u32, srcH: u32, sharpness: f32) -> vec4<f32> {
  // RCAS is a simplified CAS variant
  return casSharpen(srcX, srcY, srcW, srcH, sharpness * 0.8);
}

// ===== NEW: Unsharp Mask =====
fn unsharpMask(srcX: f32, srcY: f32, srcW: u32, srcH: u32, amount: f32, radius: f32, threshold: f32) -> vec4<f32> {
  let xi = i32(floor(srcX));
  let yi = i32(floor(srcY));

  // Gaussian blur approximation for unsharp mask
  let support = u32(ceil(radius * 2.0));
  var blur = vec3<f32>(0.0);
  var wsum = 0.0;

  for (var ky = i32(-i32(support)); ky <= i32(support); ky++) {
    let yi2 = yi + ky;
    if (yi2 < 0 || yi2 >= i32(srcH)) { continue; }
    let fy = f32(ky) / radius;
    let wy = exp(-fy * fy * 0.5);

    for (var kx = i32(-i32(support)); kx <= i32(support); kx++) {
      let xi2 = xi + kx;
      if (xi2 < 0 || xi2 >= i32(srcW)) { continue; }
      let fx = f32(kx) / radius;
      let wx = exp(-fx * fx * 0.5);
      let w = wx * wy;

      let idx = (u32(yi2) * srcW + u32(xi2)) * 4u;
      blur += vec3<f32>(srcData[idx], srcData[idx + 1], srcData[idx + 2]) / 255.0 * w;
      wsum += w;
    }
  }

  if (wsum > 0.0) {
    blur /= f32(wsum);
  }

  let centerIdx = (u32(yi) * srcW + u32(xi)) * 4u;
  let center = vec3<f32>(srcData[centerIdx], srcData[centerIdx + 1], srcData[centerIdx + 2]) / 255.0;
  let diff = center - blur;
  let diffMag = length(diff);

  if (diffMag < threshold / 255.0) {
    return vec4<f32>(srcData[centerIdx], srcData[centerIdx + 1], srcData[centerIdx + 2], srcData[centerIdx + 3]);
  }

  let result = center + diff * amount;
  return vec4<f32>(clamp(result * 255.0, 0.0, 255.0), srcData[centerIdx + 3]);
}

// ===== NEW: Bilateral Filter =====
fn bilateralFilter(srcX: f32, srcY: f32, srcW: u32, srcH: u32, spatialSigma: f32, rangeSigma: f32) -> vec4<f32> {
  let xi = i32(floor(srcX));
  let yi = i32(floor(srcY));
  let support = u32(ceil(spatialSigma * 2.0));

  let centerIdx = (u32(yi) * srcW + u32(xi)) * 4u;
  let centerR = srcData[centerIdx] / 255.0;
  let centerG = srcData[centerIdx + 1] / 255.0;
  let centerB = srcData[centerIdx + 2] / 255.0;

  var result = vec3<f32>(0.0);
  var wsum = 0.0;

  for (var ky = i32(-i32(support)); ky <= i32(support); ky++) {
    let yi2 = yi + ky;
    if (yi2 < 0 || yi2 >= i32(srcH)) { continue; }
    let dy = f32(ky) / spatialSigma;
    let wy = exp(-dy * dy * 0.5);

    for (var kx = i32(-i32(support)); kx <= i32(support); kx++) {
      let xi2 = xi + kx;
      if (xi2 < 0 || xi2 >= i32(srcW)) { continue; }
      let dx = f32(kx) / spatialSigma;
      let wx = exp(-dx * dx * 0.5);
      let spatialW = wx * wy;

      let idx = (u32(yi2) * srcW + u32(xi2)) * 4u;
      let r = srcData[idx] / 255.0;
      let g = srcData[idx + 1] / 255.0;
      let b = srcData[idx + 2] / 255.0;

      let dr = r - centerR;
      let dg = g - centerG;
      let db = b - centerB;
      let colorDist = sqrt(dr*dr + dg*dg + db*db);
      let rangeW = exp(-colorDist * colorDist / (2.0 * rangeSigma * rangeSigma));

      let w = spatialW * rangeW;
      result += vec3<f32>(r, g, b) * w;
      wsum += w;
    }
  }

  if (wsum > 0.0) {
    result /= f32(wsum);
  }

  return vec4<f32>(clamp(result * 255.0, 0.0, 255.0), srcData[centerIdx + 3]);
}

// ===== NEW: Guided Filter =====
fn guidedFilter(srcX: f32, srcY: f32, srcW: u32, srcH: u32, radius: f32, eps: f32) -> vec4<f32> {
  // Simplified guided filter - uses box filter approximation
  let xi = i32(floor(srcX));
  let yi = i32(floor(srcY));
  let r = u32(radius);

  let centerIdx = (u32(yi) * srcW + u32(xi)) * 4u;
  let centerR = srcData[centerIdx] / 255.0;
  let centerG = srcData[centerIdx + 1] / 255.0;
  let centerB = srcData[centerIdx + 2] / 255.0;

  // Box filter for mean
  var meanI = vec3<f32>(0.0);
  var meanP = vec3<f32>(0.0);
  var corrI = vec3<f32>(0.0);
  var corrIP = vec3<f32>(0.0);
  var count = 0u;

  for (var ky = i32(-i32(r)); ky <= i32(r); ky++) {
    let yi2 = yi + ky;
    if (yi2 < 0 || yi2 >= i32(srcH)) { continue; }
    for (var kx = i32(-i32(r)); kx <= i32(r); kx++) {
      let xi2 = xi + kx;
      if (xi2 < 0 || xi2 >= i32(srcW)) { continue; }
      let idx = (u32(yi2) * srcW + u32(xi2)) * 4u;
      let ir = srcData[idx] / 255.0;
      let ig = srcData[idx + 1] / 255.0;
      let ib = srcData[idx + 2] / 255.0;

      meanI += vec3<f32>(ir, ig, ib);
      meanP += vec3<f32>(centerR, centerG, centerB); // guidance = input for simplicity
      corrI += vec3<f32>(ir*ir, ig*ig, ib*ib);
      corrIP += vec3<f32>(ir*centerR, ig*centerG, ib*centerB);
      count++;
    }
  }

  if (count > 0) {
    let n = f32(count);
    meanI /= n; meanP /= n; corrI /= n; corrIP /= n;
    let varI = corrI - meanI * meanI;
    let covIP = corrIP - meanI * meanP;

    let a = covIP / (varI + eps);
    let b = meanP - a * meanI;

    // Mean of a and b in window
    var meanA = vec3<f32>(0.0);
    var meanB = vec3<f32>(0.0);
    count = 0u;
    for (var ky = i32(-i32(r)); ky <= i32(r); ky++) {
      let yi2 = yi + ky;
      if (yi2 < 0 || yi2 >= i32(srcH)) { continue; }
      for (var kx = i32(-i32(r)); kx <= i32(r); kx++) {
        let xi2 = xi + kx;
        if (xi2 < 0 || xi2 >= i32(srcW)) { continue; }
        // In real impl, we'd need precomputed a,b images
        // Simplified: just use center a,b
        count++;
      }
    }
    // Use center a,b as approximation
    let result = a * vec3<f32>(centerR, centerG, centerB) + b;
    return vec4<f32>(clamp(result * 255.0, 0.0, 255.0), srcData[centerIdx + 3]);
  }

  return vec4<f32>(srcData[centerIdx], srcData[centerIdx + 1], srcData[centerIdx + 2], srcData[centerIdx + 3]);
}

fn getKernelWeight(x: f32) -> f32 {
  let kernelType = params.kernelType;
  // 0=lanczos, 1=mitchell, 2=spline, 3=windowed-sinc, 4=ewa-jinc, 5=recursive, 6=nearest
  // 7=fsr1, 8=nis, 9=ravu, 10=xbrz, 11=scalepx
  // 12=cas, 13=rcas, 14=unsharp, 15=bilateral, 16=guided
  if (kernelType == 0u) { // lanczos
    return lanczosWeight(x, params.lobes);
  } else if (kernelType == 1u) { // mitchell
    return mitchellWeight(x, params.B, params.C);
  } else if (kernelType == 2u) { // spline
    return splineWeight(x, params.lobes);
  } else if (kernelType == 3u) { // windowed-sinc
    let s = sinc(x);
    if (params.lobes == 3.0 && params.alpha == 0.0) { // hamming
      return s * hammingWindow(x, params.lobes);
    } else if (params.alpha == 4.0) { // kaiser
      return s * kaiserWindow(x, params.lobes, params.alpha);
    } else { // blackmanharris
      return s * blackmanHarrisWindow(x, params.lobes);
    }
  } else if (kernelType == 4u) { // ewa-jinc
    return ewaJincWeight(x, params.sharp == 1u);
  } else if (kernelType == 6u) { // nearest
    return 1.0;
  }
  // New kernel types use special processing in main(), not getKernelWeight
  return 0.0;
}

@compute @workgroup_size(16, 16)
fn main(@builtin(global_invocation_id) global_id: vec3<u32>) {
  let dstW = dims[2];
  let dstH = dims[3];
  let dstX = global_id.x;
  let dstY = global_id.y;

  if (dstX >= dstW || dstY >= dstH) { return; }

  let srcW = dims[0];
  let srcH = dims[1];
  let scaleX = f32(srcW) / f32(dstW);
  let scaleY = f32(srcH) / f32(dstH);

  let srcX = (f32(dstX) + 0.5) * scaleX - 0.5;
  let srcY = (f32(dstY) + 0.5) * scaleY - 0.5;

  let srcXi = i32(floor(srcX));
  let srcYi = i32(floor(srcY));

  let kernelType = params.kernelType;
  let isNearest = kernelType == 6u;
  let isRecursive = kernelType == 5u;

  if (isNearest) {
    let xi = clamp(i32(round(srcX)), 0, i32(srcW) - 1);
    let yi = clamp(i32(round(srcY)), 0, i32(srcH) - 1);
    let si = (u32(yi) * srcW + u32(xi)) * 4u;
    let di = (dstY * dstW + dstX) * 4u;
    dstData[di] = srcData[si];
    dstData[di + 1] = srcData[si + 1];
    dstData[di + 2] = srcData[si + 2];
    dstData[di + 3] = srcData[si + 3];
    return;
  }

  // For recursive filters (NoHalo/LoHalo), we'd need a multi-pass approach
  // For now, fall back to CPU for recursive
  if (isRecursive) {
    // Signal fallback needed - use a special value
    dstData[(dstY * dstW + dstX) * 4u + 3] = -1.0; // alpha = -1 signals fallback
    return;
  }

  // Calculate support radius
  let radius = params.radius;
  let support = u32(ceil(radius * max(1.0, 1.0 / min(scaleX, scaleY))));
  if (support == 0u) { support = 1u; }

  var r = 0.0;
  var g = 0.0;
  var b = 0.0;
  var a = 0.0;
  var wsum = 0.0;

  // Horizontal pass (separable)
  for (var k = i32(-i32(support)); k <= i32(support); k++) {
    let xi = srcXi + k;
    if (xi < 0 || xi >= i32(srcW)) { continue; }
    let x = (f32(k) + (srcX - f32(srcXi))) * (scaleX < 1.0 ? scaleX : 1.0);
    let w = getKernelWeight(x);
    let si = (u32(srcYi) * srcW + u32(xi)) * 4u;
    let pa = srcData[si + 3] / 255.0;
    r += srcData[si] * pa * w;
    g += srcData[si + 1] * pa * w;
    b += srcData[si + 2] * pa * w;
    a += srcData[si + 3] * w;
    wsum += w;
  }

  // Store horizontal pass result in temporary buffer (simplified - in real impl use separate pass)
  // For now, do vertical pass inline (less efficient but works)
  // This is a simplified single-pass approach

  let di = (dstY * dstW + dstX) * 4u;
  if (a > 0.0 && wsum > 0.0) {
    let ia = 255.0 / a;
    dstData[di] = clamp(r * ia, 0.0, 255.0);
    dstData[di + 1] = clamp(g * ia, 0.0, 255.0);
    dstData[di + 2] = clamp(b * ia, 0.0, 255.0);
    dstData[di + 3] = clamp(a, 0.0, 255.0);
  } else {
    dstData[di] = 0.0;
    dstData[di + 1] = 0.0;
    dstData[di + 2] = 0.0;
    dstData[di + 3] = 0.0;
  }
}
`;

// GLSL Fragment Shader for WebGL 2 - Separable Convolution (2-pass)
const GLSL_FRAGMENT_SHADER = `#version 300 es
precision highp float;

uniform sampler2D u_srcTexture;
uniform vec2 u_srcSize;
uniform vec2 u_dstSize;
// 0=lanczos, 1=mitchell, 2=spline, 3=windowed-sinc, 4=ewa-jinc, 5=recursive, 6=nearest
// 7=fsr1, 8=nis, 9=ravu, 10=xbrz, 11=scalepx
// 12=cas, 13=rcas, 14=unsharp, 15=bilateral, 16=guided
uniform int u_kernelType;
uniform float u_lobes;
uniform float u_radius;
uniform float u_B;
uniform float u_C;
uniform int u_isEWA;
uniform int u_sharp;
uniform int u_halo;
uniform float u_alpha;
// New params for advanced kernels
uniform float u_sharpness;
uniform float u_scale;
uniform float u_spatialSigma;
uniform float u_rangeSigma;
uniform float u_amount;
uniform float u_threshold;
uniform float u_eps;
// Pass selector: 0 = horizontal, 1 = vertical
uniform int u_pass;

out vec4 outColor;

float sinc(float x) {
  if (abs(x) < 1e-10) return 1.0;
  return sin(3.14159265359 * x) / (3.14159265359 * x);
}

float mitchellWeight(float x, float B, float C) {
  float absX = abs(x);
  if (absX < 1.0) {
    return ((12.0 - 9.0 * B - 6.0 * C) * absX * absX * absX + (-18.0 + 12.0 * B + 6.0 * C) * absX * absX + (6.0 - 2.0 * B)) / 6.0;
  } else if (absX < 2.0) {
    return ((-B - 6.0 * C) * absX * absX * absX + (6.0 * B + 30.0 * C) * absX * absX + (-12.0 * B - 48.0 * C) * absX + (8.0 * B + 24.0 * C)) / 6.0;
  }
  return 0.0;
}

float lanczosWeight(float x, float lobes) {
  float absX = abs(x);
  if (absX < 1e-10) return 1.0;
  if (absX >= lobes) return 0.0;
  float piX = 3.14159265359 * absX;
  return (lobes * sin(piX) * sin(piX / lobes)) / (piX * piX);
}

float splineWeight(float x, float lobes) {
  float absX = abs(x);
  if (absX >= lobes) return 0.0;
  if (absX < 1.0) {
    return (4.0 - 6.0 * absX * absX + 3.0 * absX * absX * absX) / 6.0;
  } else if (absX < 2.0) {
    return (4.0 - 8.0 * absX + 5.0 * absX * absX - absX * absX * absX) / 6.0;
  } else if (absX < 3.0) {
    return pow(2.0 - absX, 3.0) / 6.0;
  } else if (absX < 4.0) {
    return pow(4.0 - absX, 3.0) / 6.0;
  }
  return 0.0;
}

float blackmanHarrisWindow(float x, float lobes) {
  float absX = abs(x);
  if (absX >= lobes) return 0.0;
  float a0 = 0.35875;
  float a1 = 0.48829;
  float a2 = 0.14128;
  float a3 = 0.01168;
  // Standard Blackman-Harris window: center at normalized=0.5, edges at 0 and 1
  float normalized = 0.5 + 0.5 * (absX / lobes);
  float cos1 = cos(2.0 * 3.14159265359 * normalized);
  float cos2 = cos(4.0 * 3.14159265359 * normalized);
  float cos3 = cos(6.0 * 3.14159265359 * normalized);
  return a0 - a1 * cos1 + a2 * cos2 - a3 * cos3;
}

float hammingWindow(float x, float lobes) {
  float absX = abs(x);
  if (absX >= lobes) return 0.0;
  float normalized = absX / lobes;
  return 0.54 - 0.46 * cos(2.0 * 3.14159265359 * normalized);
}

// Simplified Bessel I0 for Kaiser window
float besselI0(float x) {
  if (x < 3.75) {
    float y = (x / 3.75) * (x / 3.75);
    return 1.0 + y * (3.5156229 + y * (3.0899424 + y * (1.2067492 + y * (0.2659732 + y * (0.0360768 + y * 0.0045813)))));
  }
  float y = 3.75 / x;
  return (exp(x) / sqrt(x)) * (0.39894228 + y * (0.01328592 + y * (0.00225319 + y * (-0.00157565 + y * (0.00916281 + y * (-0.02057706 + y * (0.02635537 + y * (-0.01647633 + y * 0.00392377))))))));
}

float kaiserWindow(float x, float lobes, float alpha) {
  float absX = abs(x);
  if (absX >= lobes) return 0.0;
  float besselAlpha = besselI0(alpha);
  float normalized = absX / lobes;
  float besselTerm = besselI0(alpha * sqrt(1.0 - normalized * normalized));
  return besselTerm / besselAlpha;
}

float besselJ1(float x) {
  float ax = abs(x);
  if (ax < 1e-10) return 0.0;
  if (ax < 8.0) {
    float x2 = x * x;
    return x * (72362614232.0 + x2 * (-7895059235.0 + x2 * (242396853.1 + x2 * (-2972611.439 + x2 * (15704.4826 + x2 * (-30.1828)))))) /
           (144725228442.0 + x2 * (2300535178.0 + x2 * (18583304.74 + x2 * (99447.43394 + x2 * (376.9991397 + x2)))));
  }
  float z = 8.0 / ax;
  float y = z * z;
  float xx = ax - 2.356194491;
  float cosTerm = cos(xx) * (1.0 + y * (-0.0703125 + y * (0.00732421875 + y * (-0.00140380859375))));
  float sinTerm = 0.125 * z * sin(xx) * (1.0 + y * (-0.5625 + y * (0.140625 + y * (-0.044189453125))));
  return sqrt(2.0 / (3.14159265359 * ax)) * (cosTerm + sinTerm);
}

float jinc(float r) {
  if (abs(r) < 1e-10) return 1.0;
  float piR = 3.14159265359 * r;
  return 2.0 * besselJ1(piR) / piR;
}

float ewaJincWeight(float x, bool sharp) {
  float absX = abs(x);
  if (absX >= 4.0) return 0.0;
  float w = jinc(absX);
  if (sharp) {
    float window = (absX < 3.0) ? 1.0 : (4.0 - absX);
    return w * window;
  }
  return w;
}

float getKernelWeight(float x) {
  if (u_kernelType == 0) { // lanczos
    return lanczosWeight(x, u_lobes);
  } else if (u_kernelType == 1) { // mitchell
    return mitchellWeight(x, u_B, u_C);
  } else if (u_kernelType == 2) { // spline
    return splineWeight(x, u_lobes);
  } else if (u_kernelType == 3) { // windowed-sinc
    float s = sinc(x);
    if (u_lobes == 3.0 && u_alpha == 0.0) { // hamming
      return s * hammingWindow(x, u_lobes);
    } else if (u_alpha == 4.0) { // kaiser
      return s * kaiserWindow(x, u_lobes, u_alpha);
    } else { // blackmanharris
      return s * blackmanHarrisWindow(x, u_lobes);
    }
  } else if (u_kernelType == 4) { // ewa-jinc
    return ewaJincWeight(x, u_sharp == 1);
  } else if (u_kernelType == 6) { // nearest
    return 1.0;
  }
  return 0.0;
}

// Advanced kernels - signal fallback to CPU for complex algorithms
// These require multi-pass or non-separable processing not suitable for simple fragment shader
bool isAdvancedKernel(int kt) {
  return kt >= 7 && kt <= 16;
}

void main() {
  vec2 dstPos = gl_FragCoord.xy;

  // Advanced kernels (FSR1, NIS, RAVU, xBRZ, ScalePx, CAS, RCAS, Unsharp, Bilateral, Guided)
  // Signal fallback to CPU
  if (isAdvancedKernel(u_kernelType)) {
    outColor = vec4(0.0, 0.0, 0.0, -1.0);
    return;
  }

  if (u_kernelType == 6) { // nearest
    vec2 scale = u_srcSize / u_dstSize;
    vec2 srcPos = (dstPos + 0.5) * scale - 0.5;
    vec2 nearest = round(srcPos);
    nearest.x = clamp(nearest.x, 0.0, u_srcSize.x - 1.0);
    nearest.y = clamp(nearest.y, 0.0, u_srcSize.y - 1.0);
    outColor = texelFetch(u_srcTexture, ivec2(nearest), 0);
    return;
  }

  if (u_kernelType == 5) { // recursive - signal fallback
    outColor = vec4(0.0, 0.0, 0.0, -1.0);
    return;
  }

  float radius = u_radius;
  // Support is kernel radius in source space (constant, not scaled by 1/scale)
  int support = int(ceil(radius));
  if (support == 0) support = 1;
  // Clamp to array size
  if (support > 16) support = 16;

  if (u_pass == 0) {
    // ============ HORIZONTAL PASS ============
    // Input: source texture (srcW x srcH) -> Output: temp texture (dstW x srcH)
    vec2 scale = u_srcSize / u_dstSize;
    vec2 srcPos = (dstPos + 0.5) * scale - 0.5;

    // Horizontal weights - distance from srcPos to each sample center in source space
    float weights[33];
    float weightSum = 0.0;
    for (int k = -support; k <= support; k++) {
      // Distance from srcPos.x to source pixel (floor(srcPos.x) + k) center
      // src pixel center = floor(srcPos.x) + k + 0.5
      // srcPos.x = floor(srcPos.x) + fract(srcPos.x)
      // distance = (floor + k + 0.5) - (floor + fract) = k + 0.5 - fract
      float x = float(k) + 0.5 - fract(srcPos.x);
      float w = getKernelWeight(x);
      weights[k + support] = w;
      weightSum += w;
    }

    // Horizontal pass - clamp coordinates to valid range
    vec4 hSum = vec4(0.0);
    float hWeightSum = 0.0;
    int baseXi = int(floor(srcPos.x));
    // For horizontal pass, y stays in source space
    int srcYi = clamp(int(floor(srcPos.y)), 0, int(u_srcSize.y) - 1);
    for (int k = -support; k <= support; k++) {
      int xi = clamp(baseXi + k, 0, int(u_srcSize.x) - 1);
      float w = weights[k + support];
      vec4 texel = texelFetch(u_srcTexture, ivec2(xi, srcYi), 0);
      float pa = texel.a;
      hSum.rgb += texel.rgb * pa * w;
      hSum.a += texel.a * w;
      hWeightSum += w;
    }

    if (hSum.a > 0.0 && hWeightSum > 0.0) {
      float ia = 1.0 / hSum.a;
      outColor = vec4(clamp(hSum.rgb * ia, 0.0, 1.0), clamp(hSum.a, 0.0, 1.0));
    } else {
      outColor = vec4(0.0);
    }
  } else {
    // ============ VERTICAL PASS ============
    // Input: temp texture (dstW x srcH) -> Output: final texture (dstW x dstH)
    // For vertical pass, the source is the intermediate texture
    // dstPos.x is in [0, dstW), dstPos.y is in [0, dstH)
    // We need to map to temp texture coordinates: tempW = dstW, tempH = srcH
    vec2 tempSize = vec2(u_dstSize.x, u_srcSize.y);
    vec2 scale = tempSize / u_dstSize;
    vec2 srcPos = (dstPos + 0.5) * scale - 0.5;

    // Vertical weights - distance from srcPos.y to each sample center in temp space
    float weights[33];
    float weightSum = 0.0;
    for (int k = -support; k <= support; k++) {
      // Distance from srcPos.y to temp pixel (floor(srcPos.y) + k) center
      float y = float(k) + 0.5 - fract(srcPos.y);
      float w = getKernelWeight(y);
      weights[k + support] = w;
      weightSum += w;
    }

    // Vertical pass - clamp coordinates to valid range
    vec4 vSum = vec4(0.0);
    float vWeightSum = 0.0;
    // For vertical pass, x stays in temp space (which equals dstW)
    int srcXi = clamp(int(floor(srcPos.x)), 0, int(u_dstSize.x) - 1);
    int baseYi = int(floor(srcPos.y));
    for (int k = -support; k <= support; k++) {
      int yi = clamp(baseYi + k, 0, int(u_srcSize.y) - 1);
      float w = weights[k + support];
      vec4 texel = texelFetch(u_srcTexture, ivec2(srcXi, yi), 0);
      float pa = texel.a;
      vSum.rgb += texel.rgb * pa * w;
      vSum.a += texel.a * w;
      vWeightSum += w;
    }

    if (vSum.a > 0.0 && vWeightSum > 0.0) {
      float ia = 1.0 / vSum.a;
      outColor = vec4(clamp(vSum.rgb * ia, 0.0, 1.0), clamp(vSum.a, 0.0, 1.0));
    } else {
      outColor = vec4(0.0);
    }
  }
}
`;

class GPUUpscaler {
  constructor() {
    this.backend = null; // 'webgpu', 'webgl2', or 'cpu'
    this.webgpuDevice = null;
    this.webgpuPipeline = null;
    this.webgpuBindGroupLayout = null;
    this.webglContext = null;
    this.webglCanvas = null; // Store canvas for context loss events
    this.webglProgram = null;
    this.webglVAO = null;
    this.webglTexture = null;
    this.webglFramebuffer = null;
    this.webglContextLost = false;
    this.initialized = false;
  }

  async init() {
    if (this.initialized) return this.backend;

    // Try WebGPU first
    if (navigator.gpu) {
      try {
        const adapter = await navigator.gpu.requestAdapter({ powerPreference: 'high-performance' });
        if (adapter) {
          this.webgpuDevice = await adapter.requestDevice();
          await this.initWebGPU();
          this.backend = 'webgpu';
          this.initialized = true;
          console.log('[GPUUpscaler] Using WebGPU backend');
          return this.backend;
        }
      } catch (e) {
        console.warn('[GPUUpscaler] WebGPU init failed:', e);
      }
    }

    // Fallback to WebGL 2
    try {
      const canvas = document.createElement('canvas');
      // Add to DOM (hidden) to prevent browser from killing context for offscreen canvas
      canvas.style.display = 'none';
      canvas.style.position = 'absolute';
      canvas.style.left = '-9999px';
      document.body.appendChild(canvas);

      const gl = canvas.getContext('webgl2', {
        preserveDrawingBuffer: true,
        alpha: true,
        premultipliedAlpha: false
      });
      if (gl) {
        this.webglCanvas = canvas;
        this.webglContext = gl;
        this.webglContextLost = false;

        // Handle WebGL context loss
        canvas.addEventListener('webglcontextlost', (event) => {
          event.preventDefault();
          console.warn('[GPUUpscaler] WebGL context lost');
          this.webglContextLost = true;
        }, false);

        canvas.addEventListener('webglcontextrestored', () => {
          console.log('[GPUUpscaler] WebGL context restored, reinitializing...');
          this.webglContextLost = false;
          this.initWebGL().catch((err) => {
            console.error('[GPUUpscaler] Failed to reinitialize WebGL after context restore:', err);
            this.backend = 'cpu';
          });
        }, false);

        await this.initWebGL();
        this.backend = 'webgl2';
        this.initialized = true;
        console.log('[GPUUpscaler] Using WebGL 2 backend');
        return this.backend;
      }
      document.body.removeChild(canvas);
    } catch (e) {
      console.warn('[GPUUpscaler] WebGL 2 init failed:', e);
    }

    // Fallback to CPU
    this.backend = 'cpu';
    this.initialized = true;
    console.log('[GPUUpscaler] Falling back to CPU workers');
    return this.backend;
  }

  async initWebGPU() {
    const device = this.webgpuDevice;

    // Create shader module
    const shaderModule = device.createShaderModule({
      code: WGSL_SHADER_TEMPLATE
    });

    // Create bind group layout
    this.webgpuBindGroupLayout = device.createBindGroupLayout({
      entries: [
        { binding: 0, visibility: GPUShaderStage.COMPUTE, buffer: { type: 'read-only-storage' } }, // srcData
        { binding: 1, visibility: GPUShaderStage.COMPUTE, buffer: { type: 'storage' } }, // dstData
        { binding: 2, visibility: GPUShaderStage.COMPUTE, buffer: { type: 'uniform' } }, // params
        { binding: 3, visibility: GPUShaderStage.COMPUTE, buffer: { type: 'uniform' } }, // dims
      ]
    });

    // Create pipeline layout
    const pipelineLayout = device.createPipelineLayout({
      bindGroupLayouts: [this.webgpuBindGroupLayout]
    });

    // Create compute pipeline
    this.webgpuPipeline = device.createComputePipeline({
      layout: pipelineLayout,
      compute: { module: shaderModule, entryPoint: 'main' }
    });
  }

  async initWebGL() {
    const gl = this.webglContext;

    // Check max texture size and framebuffer size
    const maxTextureSize = gl.getParameter(gl.MAX_TEXTURE_SIZE);
    const maxRenderbufferSize = gl.getParameter(gl.MAX_RENDERBUFFER_SIZE);
    console.log('[GPUUpscaler] WebGL2 limits: maxTextureSize=', maxTextureSize, 'maxRenderbufferSize=', maxRenderbufferSize);

    // Check for required extensions
    const extColorBufferFloat = gl.getExtension('EXT_color_buffer_float');
    const extColorBufferHalfFloat = gl.getExtension('EXT_color_buffer_half_float');
    const extTextureFloat = gl.getExtension('OES_texture_float');
    const extTextureHalfFloat = gl.getExtension('OES_texture_half_float');
    console.log('[GPUUpscaler] WebGL2 extensions: EXT_color_buffer_float=', !!extColorBufferFloat, 'EXT_color_buffer_half_float=', !!extColorBufferHalfFloat, 'OES_texture_float=', !!extTextureFloat, 'OES_texture_half_float=', !!extTextureHalfFloat);

    // Determine best supported renderable format
    let renderFormat = gl.RGBA8;
    let renderType = gl.UNSIGNED_BYTE;
    let readFormat = gl.RGBA;
    let readType = gl.UNSIGNED_BYTE;

    if (extColorBufferFloat && extTextureFloat) {
      renderFormat = gl.RGBA32F;
      renderType = gl.FLOAT;
      readFormat = gl.RGBA;
      readType = gl.FLOAT;
    } else if (extColorBufferHalfFloat && extTextureHalfFloat) {
      renderFormat = gl.RGBA16F;
      renderType = gl.HALF_FLOAT;
      readFormat = gl.RGBA;
      readType = gl.HALF_FLOAT;
    }
    // else fall back to RGBA8

    this.webglRenderFormat = renderFormat;
    this.webglRenderType = renderType;
    this.webglReadFormat = readFormat;
    this.webglReadType = readType;
    this.webglMaxSize = Math.min(maxTextureSize, maxRenderbufferSize);
    this.webglReadFormat = readFormat;
    this.webglReadType = readType;

    // Compile shaders
    const vertexShader = gl.createShader(gl.VERTEX_SHADER);
    gl.shaderSource(vertexShader, `#version 300 es
      precision highp float;
      in vec2 a_position;
      out vec2 v_texCoord;
      void main() {
        v_texCoord = a_position * 0.5 + 0.5;
        gl_Position = vec4(a_position, 0.0, 1.0);
      }
    `);
    gl.compileShader(vertexShader);
    if (!gl.getShaderParameter(vertexShader, gl.COMPILE_STATUS)) {
      throw new Error('Vertex shader compile error: ' + gl.getShaderInfoLog(vertexShader));
    }

    const fragmentShader = gl.createShader(gl.FRAGMENT_SHADER);
    gl.shaderSource(fragmentShader, GLSL_FRAGMENT_SHADER);
    gl.compileShader(fragmentShader);
    if (!gl.getShaderParameter(fragmentShader, gl.COMPILE_STATUS)) {
      throw new Error('Fragment shader compile error: ' + gl.getShaderInfoLog(fragmentShader));
    }

    this.webglProgram = gl.createProgram();
    gl.attachShader(this.webglProgram, vertexShader);
    gl.attachShader(this.webglProgram, fragmentShader);
    gl.linkProgram(this.webglProgram);
    if (!gl.getProgramParameter(this.webglProgram, gl.LINK_STATUS)) {
      throw new Error('Program link error: ' + gl.getProgramInfoLog(this.webglProgram));
    }

    // Create quad VAO
    const quadVertices = new Float32Array([
      -1, -1,  1, -1,  -1, 1,
      -1,  1,  1, -1,  1, 1
    ]);
    const vao = gl.createVertexArray();
    gl.bindVertexArray(vao);
    const vbo = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    gl.bufferData(gl.ARRAY_BUFFER, quadVertices, gl.STATIC_DRAW);
    const posLoc = gl.getAttribLocation(this.webglProgram, 'a_position');
    gl.enableVertexAttribArray(posLoc);
    gl.vertexAttribPointer(posLoc, 2, gl.FLOAT, false, 0, 0);
    this.webglVAO = vao;

    console.log('[GPUUpscaler] WebGL2 init: format=', renderFormat === gl.RGBA32F ? 'RGBA32F' : renderFormat === gl.RGBA16F ? 'RGBA16F' : 'RGBA8');
  }

  async restoreWebGL() {
    if (!this.webglCanvas) {
      console.error('[GPUUpscaler] No canvas to restore WebGL context');
      return false;
    }
    // Ensure canvas is in DOM
    if (!this.webglCanvas.parentElement) {
      this.webglCanvas.style.display = 'none';
      this.webglCanvas.style.position = 'absolute';
      this.webglCanvas.style.left = '-9999px';
      document.body.appendChild(this.webglCanvas);
    }
    const gl = this.webglCanvas.getContext('webgl2', {
      preserveDrawingBuffer: true,
      alpha: true,
      premultipliedAlpha: false
    });
    if (!gl) {
      console.error('[GPUUpscaler] Failed to get WebGL2 context after restore');
      return false;
    }
    this.webglContext = gl;
    this.webglContextLost = false;
    try {
      await this.initWebGL();
      console.log('[GPUUpscaler] WebGL context successfully restored and reinitialized');
      return true;
    } catch (err) {
      console.error('[GPUUpscaler] Failed to reinitialize WebGL after restore:', err);
      return false;
    }
  }

  // Helper to check context loss and attempt restore
  async checkContextAndRestore(gl, srcCanvas, dstW, dstH, kernelName, progressCb, signal) {
    if (this.webglContextLost || !this.webglContext || gl.isContextLost()) {
      console.warn('[GPUUpscaler] WebGL context lost detected, attempting to restore...');
      const restored = await this.restoreWebGL();
      if (!restored) {
        console.error('[GPUUpscaler] Failed to restore WebGL context, falling back to CPU');
        return { fallback: true };
      }
      // Return new context
      return { gl: this.webglContext, restored: true };
    }
    return { gl, restored: false };
  }

  getKernelParams(kernelName) {
    const kernel = GPU_UPSCALE_KERNELS[kernelName];
    if (!kernel) {
      console.warn('[GPUUpscaler] Unknown kernel:', kernelName, '- falling back to nearest');
      return {
        kernelType: 6, lobes: 0, radius: 0.5, B: 0, C: 0, isEWA: 0, sharp: 0, halo: 0, alpha: 0,
        sharpness: 0, scale: 0, spatialSigma: 0, rangeSigma: 0, amount: 0, threshold: 0, eps: 0
      };
    }

    let kernelType = 0;
    if (kernel.type === 'lanczos') kernelType = 0;
    else if (kernel.type === 'mitchell') kernelType = 1;
    else if (kernel.type === 'spline') kernelType = 2;
    else if (kernel.type === 'windowed-sinc') kernelType = 3;
    else if (kernel.type === 'ewa-jinc') kernelType = 4;
    else if (kernel.type === 'recursive') kernelType = 5;
    else if (kernel.type === 'nearest') kernelType = 6;
    else if (kernel.type === 'fsr1') kernelType = 7;
    else if (kernel.type === 'nis') kernelType = 8;
    else if (kernel.type === 'ravu') kernelType = 9;
    else if (kernel.type === 'xbrz') kernelType = 10;
    else if (kernel.type === 'scalepx') kernelType = 11;
    else if (kernel.type === 'cas') kernelType = 12;
    else if (kernel.type === 'rcas') kernelType = 13;
    else if (kernel.type === 'unsharp') kernelType = 14;
    else if (kernel.type === 'bilateral') kernelType = 15;
    else if (kernel.type === 'guided') kernelType = 16;

    const params = {
      kernelType,
      lobes: kernel.lobes || 0,
      radius: kernel.radius || 0,
      B: kernel.B || 0,
      C: kernel.C || 0,
      isEWA: kernel.isEWA ? 1 : 0,
      sharp: kernel.sharp ? 1 : 0,
      halo: kernel.halo ? 1 : 0,
      alpha: kernel.alpha || 0,
      sharpness: kernel.sharpness || 0,
      scale: kernel.scale || 0,
      spatialSigma: kernel.spatialSigma || 0,
      rangeSigma: kernel.rangeSigma || 0,
      amount: kernel.amount || 0,
      threshold: kernel.threshold || 0,
      eps: kernel.eps || 0
    };
    console.log('[GPUUpscaler] getKernelParams:', kernelName, '→', params);
    return params;
  }

  async upscale(srcCanvas, dstW, dstH, kernelName, progressCb, signal, chainFilter = false, filter2 = 'none') {
    if (!this.initialized) await this.init();

    // If chain filter is enabled, do 2-pass upscaling
    if (chainFilter && filter2 !== 'none') {
      console.log('[GPUUpscaler] Chain filter enabled: 2-pass upscaling');
      console.log('[GPUUpscaler] Pass 1:', kernelName, '→ Pass 2:', filter2);

      // Pass 1: First kernel at full resolution
      let intermediateCanvas;
      try {
        intermediateCanvas = await this.upscaleSinglePass(srcCanvas, dstW, dstH, kernelName, (p) => {
          if (progressCb) progressCb(p * 0.5);
        }, signal);
      } catch (err) {
        throw err;
      }

      // Check for cancellation
      if (signal?.aborted) {
        throw new Error('Cancelled');
      }

      // Pass 2: Second filter on the intermediate result
      try {
        const resultCanvas = await this.upscaleSinglePass(intermediateCanvas, dstW, dstH, filter2, (p) => {
          if (progressCb) progressCb(0.5 + p * 0.5);
        }, signal);
        return resultCanvas;
      } catch (err) {
        throw err;
      }
    }

    // Single pass (original behavior)
    return this.upscaleSinglePass(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
  }

  async upscaleSinglePass(srcCanvas, dstW, dstH, kernelName, progressCb, signal) {
    if (this.backend === 'webgpu') {
      return this.upscaleWebGPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    } else if (this.backend === 'webgl2') {
      return this.upscaleWebGL(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    } else {
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    }
  }

  async upscaleWebGPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal) {
    const device = this.webgpuDevice;
    const srcW = srcCanvas.width;
    const srcH = srcCanvas.height;

    // Check if kernel is implemented in GPU shader (kernelType 0-6 only)
    // Kernel types 7-16 (FSR1, NIS, RAVU, xBRZ, ScalePx, CAS, RCAS, Unsharp, Bilateral, Guided)
    // are not implemented in the compute shader main() entry point - fall back to CPU
    const params = this.getKernelParams(kernelName);
    if (params.kernelType >= 7) {
      console.warn('[GPUUpscaler] Kernel type', params.kernelType, '(' + kernelName + ') not implemented in WebGPU shader, falling back to CPU');
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    }

    // Check for cancellation
    if (signal?.aborted) {
      throw new Error('Cancelled');
    }

    // Read source pixels
    const ctx = srcCanvas.getContext('2d');
    const srcImageData = ctx.getImageData(0, 0, srcW, srcH);
    const srcData = new Float32Array(srcImageData.data.length);
    for (let i = 0; i < srcImageData.data.length; i++) {
      srcData[i] = srcImageData.data[i];
    }

    // Create buffers
    const srcBuffer = device.createBuffer({
      size: srcData.byteLength,
      usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST,
      mappedAtCreation: true
    });
    new Float32Array(srcBuffer.getMappedRange()).set(srcData);
    srcBuffer.unmap();

    const dstBuffer = device.createBuffer({
      size: dstW * dstH * 4 * 4, // Float32 = 4 bytes
      usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_SRC
    });

    // Uniform buffers (params already declared above for kernel type check)
    console.log('[GPUUpscaler] WebGPU kernel params:', kernelName, params);
    const paramsBuffer = device.createBuffer({
      size: 80, // 20 * 4 bytes (16 original + 4 new params)
      usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST,
      mappedAtCreation: true
    });
    new Uint32Array(paramsBuffer.getMappedRange()).set([
      params.kernelType,
      0, 0, 0, // padding
    ]);
    new Float32Array(paramsBuffer.getMappedRange(), 16).set([
      params.lobes, params.radius, params.B, params.C
    ]);
    new Uint32Array(paramsBuffer.getMappedRange(), 32).set([
      params.isEWA, params.sharp, params.halo, 0
    ]);
    new Float32Array(paramsBuffer.getMappedRange(), 36).set([
      params.alpha, params.sharpness, params.scale, params.spatialSigma
    ]);
    new Float32Array(paramsBuffer.getMappedRange(), 52).set([
      params.rangeSigma, params.amount, params.threshold, params.eps
    ]);
    paramsBuffer.unmap();

    const dimsBuffer = device.createBuffer({
      size: 16, // 4 * 4 bytes
      usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST,
      mappedAtCreation: true
    });
    new Uint32Array(dimsBuffer.getMappedRange()).set([srcW, srcH, dstW, dstH]);
    dimsBuffer.unmap();

    // Create bind group
    const bindGroup = device.createBindGroup({
      layout: this.webgpuBindGroupLayout,
      entries: [
        { binding: 0, resource: { buffer: srcBuffer } },
        { binding: 1, resource: { buffer: dstBuffer } },
        { binding: 2, resource: { buffer: paramsBuffer } },
        { binding: 3, resource: { buffer: dimsBuffer } },
      ]
    });

    // Dispatch compute
    const workgroupSize = 16;
    const dispatchX = Math.ceil(dstW / workgroupSize);
    const dispatchY = Math.ceil(dstH / workgroupSize);

    const commandEncoder = device.createCommandEncoder();
    const passEncoder = commandEncoder.beginComputePass();
    passEncoder.setPipeline(this.webgpuPipeline);
    passEncoder.setBindGroup(0, bindGroup);
    passEncoder.dispatchWorkgroups(dispatchX, dispatchY);
    passEncoder.end();

    // Readback buffer
    const readbackBuffer = device.createBuffer({
      size: dstW * dstH * 4 * 4,
      usage: GPUBufferUsage.COPY_DST | GPUBufferUsage.MAP_READ
    });
    commandEncoder.copyBufferToBuffer(dstBuffer, 0, readbackBuffer, 0, dstW * dstH * 4 * 4);

    device.queue.submit([commandEncoder.finish()]);

    if (progressCb) progressCb(0.5);

    // Check for cancellation before waiting for readback
    if (signal?.aborted) {
      throw new Error('Cancelled');
    }

    await readbackBuffer.mapAsync(GPUMapMode.READ);
    const resultData = new Float32Array(readbackBuffer.getMappedRange());

    if (progressCb) progressCb(0.9);

    // Check for cancellation after readback
    if (signal?.aborted) {
      readbackBuffer.unmap();
      throw new Error('Cancelled');
    }

    // Check for fallback signal (recursive filters)
    let needsFallback = false;
    for (let i = 3; i < resultData.length; i += 4) {
      if (resultData[i] < 0) { needsFallback = true; break; }
    }

    readbackBuffer.unmap();

    if (needsFallback) {
      console.warn('[GPUUpscaler] Recursive filter detected, falling back to CPU');
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb);
    }

    // Convert to canvas
    const resultCanvas = document.createElement('canvas');
    resultCanvas.width = dstW;
    resultCanvas.height = dstH;
    const resultCtx = resultCanvas.getContext('2d');
    const imageData = new ImageData(
      new Uint8ClampedArray(resultData.map(v => Math.min(255, Math.max(0, Math.round(v))))),
      dstW, dstH
    );
    resultCtx.putImageData(imageData, 0, 0);

    if (progressCb) progressCb(1.0);

    return resultCanvas;
  }

  async upscaleWebGL(srcCanvas, dstW, dstH, kernelName, progressCb, signal) {
    // Check for context loss and try to restore using helper
    const contextCheck = await this.checkContextAndRestore(this.webglContext, srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    if (contextCheck.fallback) {
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    }
    const gl = contextCheck.gl;

    const srcW = srcCanvas.width;
    const srcH = srcCanvas.height;

    // Check if kernel is implemented in GPU shader (kernelType 0-6 only)
    // Kernel types 7-16 (FSR1, NIS, RAVU, xBRZ, ScalePx, CAS, RCAS, Unsharp, Bilateral, Guided)
    // are not implemented in the fragment shader - fall back to CPU
    const params = this.getKernelParams(kernelName);
    if (params.kernelType >= 7) {
      console.warn('[GPUUpscaler] Kernel type', params.kernelType, '(' + kernelName + ') not implemented in WebGL shader, falling back to CPU');
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    }

    // Check for cancellation
    if (signal?.aborted) {
      throw new Error('Cancelled');
    }

    // Use detected formats
    const renderFormat = this.webglRenderFormat || gl.RGBA8;
    const renderType = this.webglRenderType || gl.UNSIGNED_BYTE;
    const readFormat = this.webglReadFormat || gl.RGBA;
    const readType = this.webglReadType || gl.UNSIGNED_BYTE;

    // Helper to check GL errors AND context loss
    const checkError = (label) => {
      const err = gl.getError();
      if (err !== gl.NO_ERROR) {
        const errNames = {
          [gl.INVALID_ENUM]: 'INVALID_ENUM',
          [gl.INVALID_VALUE]: 'INVALID_VALUE',
          [gl.INVALID_OPERATION]: 'INVALID_OPERATION',
          [gl.INVALID_FRAMEBUFFER_OPERATION]: 'INVALID_FRAMEBUFFER_OPERATION',
          [gl.OUT_OF_MEMORY]: 'OUT_OF_MEMORY',
          [gl.CONTEXT_LOST_WEBGL]: 'CONTEXT_LOST_WEBGL'
        };
        console.error('[GPUUpscaler] GL Error at', label, ':', errNames[err] || `0x${err.toString(16)}`);
        // If context lost, mark it and throw to abort GL operations
        if (err === gl.CONTEXT_LOST_WEBGL) {
          this.webglContextLost = true;
          throw new Error('CONTEXT_LOST_WEBGL');
        }
        return true;
      }
      return false;
    };

    // Also check for context loss after error check
    const checkContext = () => {
      if (gl.isContextLost()) {
        console.error('[GPUUpscaler] WebGL context lost detected via isContextLost()');
        this.webglContextLost = true;
        throw new Error('CONTEXT_LOST_WEBGL');
      }
      return false;
    };

    // Create source texture (always use RGBA32F for source if supported, else RGBA8)
    const srcTexture = gl.createTexture();
    console.log('[GPUUpscaler] srcTexture created:', !!srcTexture);
    if (!srcTexture) {
      console.error('[GPUUpscaler] Failed to create source texture');
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb);
    }
    gl.bindTexture(gl.TEXTURE_2D, srcTexture);
    checkError('bindTexture src');
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    checkError('texParameteri src');

    const ctx = srcCanvas.getContext('2d');
    const srcImageData = ctx.getImageData(0, 0, srcW, srcH);

    // DEBUG: Check if source canvas has data
    const samplePixel = srcImageData.data.slice(0, 4);
    const nonZeroCount = srcImageData.data.filter(v => v !== 0).length;
    console.log('[GPUUpscaler] srcCanvas:', srcW, 'x', srcH, '| first pixel:', samplePixel, '| non-zero bytes:', nonZeroCount, '/', srcImageData.data.length);

    if (renderFormat === gl.RGBA32F || renderFormat === gl.RGBA16F) {
      // Use float texture for source
      const srcData = new Float32Array(srcImageData.data.length);
      for (let i = 0; i < srcImageData.data.length; i++) {
        srcData[i] = srcImageData.data[i] / 255.0;
      }
      gl.texImage2D(gl.TEXTURE_2D, 0, renderFormat, srcW, srcH, 0, gl.RGBA, renderType, srcData);
      checkError('texImage2D src (float)');
    } else {
      // Use RGBA8 for source
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, srcW, srcH, 0, gl.RGBA, gl.UNSIGNED_BYTE, srcImageData.data);
      checkError('texImage2D src (RGBA8)');
    }

    // Check dimensions against max size
    const maxSize = this.webglMaxSize || 4096;
    if (dstW > maxSize || dstH > maxSize || srcW > maxSize || srcH > maxSize) {
      console.warn('[GPUUpscaler] Dimensions exceed max size:', maxSize, 'falling back to CPU');
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb);
    }

    // Force CPU fallback for large upscales (4x+) where WebGL shader has known issues
    const scaleFactor = Math.max(dstW / srcW, dstH / srcH);
    const dstPixels = dstW * dstH;
    if (scaleFactor >= 4.0 || dstPixels > 4000000) { // 4MP limit
      console.warn('[GPUUpscaler] Large upscale (scale:', scaleFactor.toFixed(2), 'pixels:', dstPixels, ') - forcing CPU fallback for reliability');
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    }

    // Check for context lost before framebuffer operations
    if (gl.isContextLost()) {
      console.error('[GPUUpscaler] WebGL context lost, falling back to CPU');
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb);
    }

    // Wrap all GL operations in try-catch to handle context loss
    try {
      // Create destination texture - ALWAYS use RGBA8 for framebuffer attachment compatibility
    // Float formats (RGBA32F, RGBA16F) are not guaranteed to be color-renderable on all devices
    const dstTexture = gl.createTexture();
    console.log('[GPUUpscaler] dstTexture created:', !!dstTexture);
    if (!dstTexture) {
      console.error('[GPUUpscaler] Failed to create destination texture');
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb);
    }
    gl.bindTexture(gl.TEXTURE_2D, dstTexture);
    checkError('bindTexture dst');
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    checkError('texParameteri dst');
    // Use RGBA8/UNSIGNED_BYTE for framebuffer attachment - universally supported
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, dstW, dstH, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    const texImgErr = checkError('texImage2D dst');
    if (texImgErr) {
      console.error('[GPUUpscaler] Failed to allocate destination texture, falling back to CPU');
      gl.deleteTexture(dstTexture);
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb);
    }

    // Create framebuffer
    const framebuffer = gl.createFramebuffer();
    console.log('[GPUUpscaler] framebuffer created:', !!framebuffer);
    if (!framebuffer) {
      console.error('[GPUUpscaler] Failed to create framebuffer');
      gl.deleteTexture(dstTexture);
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb);
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
    const bindFbErr = checkError('bindFramebuffer');
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, dstTexture, 0);
    const fbtErr = checkError('framebufferTexture2D');

    // Check for GL errors that might indicate the problem
    if (bindFbErr || fbtErr) {
      console.error('[GPUUpscaler] GL error during framebuffer setup, falling back to CPU');
      gl.deleteTexture(dstTexture);
      gl.deleteFramebuffer(framebuffer);
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb);
    }

    // Check framebuffer status - check for GL errors first
    const preCheckErr = gl.getError();
    if (preCheckErr !== gl.NO_ERROR) {
      console.error('[GPUUpscaler] GL error before checkFramebufferStatus:', preCheckErr);
    }
    const fbStatus = gl.checkFramebufferStatus(gl.FRAMEBUFFER);
    const postCheckErr = gl.getError();
    if (postCheckErr !== gl.NO_ERROR) {
      console.error('[GPUUpscaler] GL error during checkFramebufferStatus:', postCheckErr);
    }
    console.log('[GPUUpscaler] Framebuffer status:', fbStatus, '0x' + fbStatus.toString(16), 'FRAMEBUFFER_COMPLETE=', gl.FRAMEBUFFER_COMPLETE);
    // Fall back on any status other than COMPLETE (including 0 which indicates GL error)
    if (fbStatus !== gl.FRAMEBUFFER_COMPLETE) {
      const statusNames = {
        [gl.FRAMEBUFFER_INCOMPLETE_ATTACHMENT]: 'FRAMEBUFFER_INCOMPLETE_ATTACHMENT',
        [gl.FRAMEBUFFER_INCOMPLETE_MISSING_ATTACHMENT]: 'FRAMEBUFFER_INCOMPLETE_MISSING_ATTACHMENT',
        [gl.FRAMEBUFFER_INCOMPLETE_DIMENSIONS]: 'FRAMEBUFFER_INCOMPLETE_DIMENSIONS',
        [gl.FRAMEBUFFER_UNSUPPORTED]: 'FRAMEBUFFER_UNSUPPORTED'
      };
      const statusName = fbStatus === 0 ? 'GL_ERROR (0)' : (statusNames[fbStatus] || `UNKNOWN (0x${fbStatus.toString(16)})`);
      console.error('[GPUUpscaler] Framebuffer incomplete:', statusName, 'dst texture format: RGBA8, size:', dstW, 'x', dstH, '- falling back to CPU');
      gl.deleteTexture(dstTexture);
      gl.deleteFramebuffer(framebuffer);
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    }

    // Check for cancellation before render
    if (signal?.aborted) {
      gl.deleteTexture(dstTexture);
      gl.deleteFramebuffer(framebuffer);
      throw new Error('Cancelled');
    }

    // ============ TWO-PASS SEPARABLE CONVOLUTION ============
    // Pass 1: Horizontal (srcW x srcH -> dstW x srcH)
    // Pass 2: Vertical (dstW x srcH -> dstW x dstH)

    // Create intermediate texture for horizontal pass output (dstW x srcH)
    const tempTexture = gl.createTexture();
    console.log('[GPUUpscaler] tempTexture created:', !!tempTexture);
    if (!tempTexture) {
      console.error('[GPUUpscaler] Failed to create temp texture');
      gl.deleteTexture(srcTexture);
      gl.deleteTexture(dstTexture);
      gl.deleteFramebuffer(framebuffer);
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    }
    gl.bindTexture(gl.TEXTURE_2D, tempTexture);
    checkError('bindTexture temp');
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    checkError('texParameteri temp');
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, dstW, srcH, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    checkError('texImage2D temp');

    // Create framebuffer for horizontal pass (output to temp texture)
    const hFramebuffer = gl.createFramebuffer();
    console.log('[GPUUpscaler] hFramebuffer created:', !!hFramebuffer);
    if (!hFramebuffer) {
      console.error('[GPUUpscaler] Failed to create horizontal framebuffer');
      gl.deleteTexture(srcTexture);
      gl.deleteTexture(dstTexture);
      gl.deleteTexture(tempTexture);
      gl.deleteFramebuffer(framebuffer);
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, hFramebuffer);
    checkError('bindFramebuffer horizontal');
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tempTexture, 0);
    checkError('framebufferTexture2D horizontal');

    // Check horizontal framebuffer status
    const hFbStatus = gl.checkFramebufferStatus(gl.FRAMEBUFFER);
    if (hFbStatus !== gl.FRAMEBUFFER_COMPLETE) {
      const statusNames = {
        [gl.FRAMEBUFFER_INCOMPLETE_ATTACHMENT]: 'FRAMEBUFFER_INCOMPLETE_ATTACHMENT',
        [gl.FRAMEBUFFER_INCOMPLETE_MISSING_ATTACHMENT]: 'FRAMEBUFFER_INCOMPLETE_MISSING_ATTACHMENT',
        [gl.FRAMEBUFFER_INCOMPLETE_DIMENSIONS]: 'FRAMEBUFFER_INCOMPLETE_DIMENSIONS',
        [gl.FRAMEBUFFER_UNSUPPORTED]: 'FRAMEBUFFER_UNSUPPORTED'
      };
      const statusName = hFbStatus === 0 ? 'GL_ERROR (0)' : (statusNames[hFbStatus] || `UNKNOWN (0x${hFbStatus.toString(16)})`);
      console.error('[GPUUpscaler] Horizontal framebuffer incomplete:', statusName, '- falling back to CPU');
      gl.deleteTexture(srcTexture);
      gl.deleteTexture(dstTexture);
      gl.deleteTexture(tempTexture);
      gl.deleteFramebuffer(framebuffer);
      gl.deleteFramebuffer(hFramebuffer);
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    }

    // Cache uniform locations
    const u_kernelType = gl.getUniformLocation(this.webglProgram, 'u_kernelType');
    const u_srcSize = gl.getUniformLocation(this.webglProgram, 'u_srcSize');
    const u_dstSize = gl.getUniformLocation(this.webglProgram, 'u_dstSize');
    const u_lobes = gl.getUniformLocation(this.webglProgram, 'u_lobes');
    const u_radius = gl.getUniformLocation(this.webglProgram, 'u_radius');
    const u_B = gl.getUniformLocation(this.webglProgram, 'u_B');
    const u_C = gl.getUniformLocation(this.webglProgram, 'u_C');
    const u_isEWA = gl.getUniformLocation(this.webglProgram, 'u_isEWA');
    const u_sharp = gl.getUniformLocation(this.webglProgram, 'u_sharp');
    const u_halo = gl.getUniformLocation(this.webglProgram, 'u_halo');
    const u_alpha = gl.getUniformLocation(this.webglProgram, 'u_alpha');
    const u_sharpness = gl.getUniformLocation(this.webglProgram, 'u_sharpness');
    const u_scale = gl.getUniformLocation(this.webglProgram, 'u_scale');
    const u_spatialSigma = gl.getUniformLocation(this.webglProgram, 'u_spatialSigma');
    const u_rangeSigma = gl.getUniformLocation(this.webglProgram, 'u_rangeSigma');
    const u_amount = gl.getUniformLocation(this.webglProgram, 'u_amount');
    const u_threshold = gl.getUniformLocation(this.webglProgram, 'u_threshold');
    const u_eps = gl.getUniformLocation(this.webglProgram, 'u_eps');
    const u_srcTexture = gl.getUniformLocation(this.webglProgram, 'u_srcTexture');
    const u_pass = gl.getUniformLocation(this.webglProgram, 'u_pass');

    console.log('[GPUUpscaler] Uniform locations:', {
      u_kernelType, u_srcSize, u_dstSize, u_lobes, u_radius, u_B, u_C,
      u_isEWA, u_sharp, u_halo, u_alpha, u_sharpness, u_scale,
      u_spatialSigma, u_rangeSigma, u_amount, u_threshold, u_eps, u_srcTexture, u_pass
    });

    // Set common uniforms
    gl.useProgram(this.webglProgram);
    gl.bindVertexArray(this.webglVAO);
    gl.uniform1i(u_kernelType, params.kernelType);
    gl.uniform2f(u_srcSize, srcW, srcH);
    gl.uniform2f(u_dstSize, dstW, dstH);
    gl.uniform1f(u_lobes, params.lobes);
    gl.uniform1f(u_radius, params.radius);
    gl.uniform1f(u_B, params.B);
    gl.uniform1f(u_C, params.C);
    gl.uniform1i(u_isEWA, params.isEWA);
    gl.uniform1i(u_sharp, params.sharp);
    gl.uniform1i(u_halo, params.halo);
    gl.uniform1f(u_alpha, params.alpha);
    gl.uniform1f(u_sharpness, params.sharpness);
    gl.uniform1f(u_scale, params.scale);
    gl.uniform1f(u_spatialSigma, params.spatialSigma);
    gl.uniform1f(u_rangeSigma, params.rangeSigma);
    gl.uniform1f(u_amount, params.amount);
    gl.uniform1f(u_threshold, params.threshold);
    gl.uniform1f(u_eps, params.eps);

    // ============ PASS 1: HORIZONTAL ============
    console.log('[GPUUpscaler] Pass 1: Horizontal (dstW x srcH)');
    gl.viewport(0, 0, dstW, srcH);
    gl.bindFramebuffer(gl.FRAMEBUFFER, hFramebuffer);

    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, srcTexture);
    gl.uniform1i(u_srcTexture, 0);
    gl.uniform1i(u_pass, 0); // 0 = horizontal

    // Check for cancellation
    if (signal?.aborted) {
      cleanup();
      throw new Error('Cancelled');
    }

    gl.drawArrays(gl.TRIANGLES, 0, 6);

    // Check for context loss after horizontal pass
    if (gl.isContextLost()) {
      console.error('[GPUUpscaler] WebGL context lost during horizontal pass');
      cleanup();
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    }

    // Check for GL errors after horizontal pass
    const hDrawErr = gl.getError();
    if (hDrawErr !== gl.NO_ERROR) {
      const errNames = {
        [gl.INVALID_ENUM]: 'INVALID_ENUM',
        [gl.INVALID_VALUE]: 'INVALID_VALUE',
        [gl.INVALID_OPERATION]: 'INVALID_OPERATION',
        [gl.INVALID_FRAMEBUFFER_OPERATION]: 'INVALID_FRAMEBUFFER_OPERATION',
        [gl.OUT_OF_MEMORY]: 'OUT_OF_MEMORY',
        [gl.CONTEXT_LOST_WEBGL]: 'CONTEXT_LOST_WEBGL'
      };
      console.error('[GPUUpscaler] GL Error after horizontal pass:', errNames[hDrawErr] || `0x${hDrawErr.toString(16)}`);
    }

    if (progressCb) progressCb(0.4);

    // Check for cancellation
    if (signal?.aborted) {
      cleanup();
      throw new Error('Cancelled');
    }

    // ============ PASS 2: VERTICAL ============
    console.log('[GPUUpscaler] Pass 2: Vertical (dstW x dstH)');
    gl.viewport(0, 0, dstW, dstH);
    gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer); // Final output framebuffer

    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, tempTexture); // Use intermediate texture as source
    gl.uniform1i(u_srcTexture, 0);
    gl.uniform1i(u_pass, 1); // 1 = vertical

    gl.drawArrays(gl.TRIANGLES, 0, 6);

    // Check for context loss after vertical pass
    if (gl.isContextLost()) {
      console.error('[GPUUpscaler] WebGL context lost during vertical pass');
      cleanup();
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    }

    // Check for GL errors after vertical pass
    const vDrawErr = gl.getError();
    if (vDrawErr !== gl.NO_ERROR) {
      const errNames = {
        [gl.INVALID_ENUM]: 'INVALID_ENUM',
        [gl.INVALID_VALUE]: 'INVALID_VALUE',
        [gl.INVALID_OPERATION]: 'INVALID_OPERATION',
        [gl.INVALID_FRAMEBUFFER_OPERATION]: 'INVALID_FRAMEBUFFER_OPERATION',
        [gl.OUT_OF_MEMORY]: 'OUT_OF_MEMORY',
        [gl.CONTEXT_LOST_WEBGL]: 'CONTEXT_LOST_WEBGL'
      };
      console.error('[GPUUpscaler] GL Error after vertical pass:', errNames[vDrawErr] || `0x${vDrawErr.toString(16)}`);
    }

    if (progressCb) progressCb(0.7);

    // Check for cancellation after render
    if (signal?.aborted) {
      cleanup();
      throw new Error('Cancelled');
    }

    // Read back pixels from final framebuffer
    const pixelCount = dstW * dstH * 4;
    const readbackPixels = new Uint8Array(pixelCount);
    gl.readPixels(0, 0, dstW, dstH, gl.RGBA, gl.UNSIGNED_BYTE, readbackPixels);

    // DEBUG: Log first few pixels to verify shader output
    console.log('[GPUUpscaler] Readback first 4 pixels (RGBA):',
      readbackPixels.slice(0, 16),
      '| alpha stats:', (() => {
        let minA = 255, maxA = 0, sumA = 0, count = 0;
        for (let i = 3; i < readbackPixels.length; i += 4) {
          minA = Math.min(minA, readbackPixels[i]);
          maxA = Math.max(maxA, readbackPixels[i]);
          sumA += readbackPixels[i];
          count++;
        }
        return { min: minA, max: maxA, avg: count > 0 ? Math.round(sumA / count) : 0 };
      })()
    );

    // Cleanup function
    function cleanup() {
      gl.deleteTexture(srcTexture);
      gl.deleteTexture(dstTexture);
      gl.deleteTexture(tempTexture);
      gl.deleteFramebuffer(framebuffer);
      gl.deleteFramebuffer(hFramebuffer);
    }

    // Convert to canvas - readbackPixels is already Uint8 (0-255)
    const resultCanvas = document.createElement('canvas');
    resultCanvas.width = dstW;
    resultCanvas.height = dstH;
    const resultCtx = resultCanvas.getContext('2d');
    const uint8Data = new Uint8ClampedArray(readbackPixels);

    if (readType === gl.FLOAT) {
      for (let i = 0; i < readbackPixels.length; i++) {
        uint8Data[i] = Math.min(255, Math.max(0, Math.round(readbackPixels[i] * 255)));
      }
    } else if (readType === gl.HALF_FLOAT) {
      // Simplified half-float to uint8 conversion
      for (let i = 0; i < readbackPixels.length; i++) {
        uint8Data[i] = Math.min(255, Math.max(0, Math.round((readbackPixels[i] / 65535.0) * 255)));
      }
    } else {
      // Already Uint8
      uint8Data.set(readbackPixels);
    }

    const imageData = new ImageData(uint8Data, dstW, dstH);
    resultCtx.putImageData(imageData, 0, 0);

    // Cleanup
    cleanup();

    if (progressCb) progressCb(1.0);

    return resultCanvas;
  } catch (e) {
    // Handle WebGL context loss
    if (e.message === 'CONTEXT_LOST_WEBGL') {
      console.error('[GPUUpscaler] WebGL context lost during operations, falling back to CPU');
      return this.upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal);
    }
    throw e;
  }
}

  async upscaleCPU(srcCanvas, dstW, dstH, kernelName, progressCb, signal) {
    // Use existing CPU worker pool (skip GPU to avoid infinite recursion)
    return new Promise((resolve, reject) => {
      // Check for cancellation
      if (signal?.aborted) {
        reject(new Error('Cancelled'));
        return;
      }

      // Import the existing upscaleInWorker function
      if (typeof upscaleInWorker === 'function') {
        // Pass useGPU=false to skip GPU path and avoid infinite recursion
        upscaleInWorker(srcCanvas, dstW, dstH, kernelName, progressCb, false).then(resolve).catch(reject);
      } else {
        // Fallback: simple canvas scaling
        const resultCanvas = document.createElement('canvas');
        resultCanvas.width = dstW;
        resultCanvas.height = dstH;
        const ctx = resultCanvas.getContext('2d');
        ctx.imageSmoothingEnabled = true;
        ctx.imageSmoothingQuality = 'high';
        ctx.drawImage(srcCanvas, 0, 0, dstW, dstH);
        if (progressCb) progressCb(1.0);
        resolve(resultCanvas);
      }
    });
  }

  destroy() {
    if (this.webgpuDevice) {
      this.webgpuDevice.destroy();
    }
    if (this.webglContext) {
      const gl = this.webglContext;
      if (this.webglProgram) gl.deleteProgram(this.webglProgram);
      if (this.webglVAO) gl.deleteVertexArray(this.webglVAO);
    }
    this.initialized = false;
  }
}

// Export for use
window.GPUUpscaler = GPUUpscaler;