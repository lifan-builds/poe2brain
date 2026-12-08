// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
//! Bit-identical CPython `random.Random(int_seed)` MT19937 PRNG implementation.

use std::f64::consts::TAU;

const N: usize = 624;
const M: usize = 397;
const MATRIX_A: u32 = 0x9908_b0df;
const UPPER_MASK: u32 = 0x8000_0000;
const LOWER_MASK: u32 = 0x7fff_ffff;

/// CPython-compatible Mersenne Twister (MT19937) matching `random.Random(seed)`.
#[derive(Clone, Debug)]
pub struct PyMt19937 {
    mt: [u32; N],
    index: usize,
    gauss_next: Option<f64>,
}

impl PyMt19937 {
    pub fn from_u64(seed: u64) -> Self {
        let key_buf: [u32; 2];
        let key: &[u32] = if seed <= u32::MAX as u64 {
            key_buf = [seed as u32, 0];
            &key_buf[..1]
        } else {
            key_buf = [seed as u32, (seed >> 32) as u32];
            &key_buf[..2]
        };
        Self::from_key_slice(key)
    }

    pub fn from_key_slice(init_key: &[u32]) -> Self {
        let mut mt = [0u32; N];
        mt[0] = 19_650_218;
        for mti in 1..N {
            mt[mti] = 1_812_433_253u32
                .wrapping_mul(mt[mti - 1] ^ (mt[mti - 1] >> 30))
                .wrapping_add(mti as u32);
        }

        let key_len = init_key.len();
        let mut i = 1usize;
        let mut j = 0usize;
        let mut k = N.max(key_len);
        while k > 0 {
            mt[i] = (mt[i] ^ (mt[i - 1] ^ (mt[i - 1] >> 30)).wrapping_mul(1_664_525))
                .wrapping_add(init_key[j])
                .wrapping_add(j as u32);
            i += 1;
            j += 1;
            if i >= N {
                mt[0] = mt[N - 1];
                i = 1;
            }
            if j >= key_len {
                j = 0;
            }
            k -= 1;
        }
        for _ in 0..(N - 1) {
            mt[i] = (mt[i] ^ (mt[i - 1] ^ (mt[i - 1] >> 30)).wrapping_mul(1_566_083_941))
                .wrapping_sub(i as u32);
            i += 1;
            if i >= N {
                mt[0] = mt[N - 1];
                i = 1;
            }
        }
        mt[0] = 0x8000_0000;

        Self {
            mt,
            index: N,
            gauss_next: None,
        }
    }

    #[inline]
    pub fn next_u32(&mut self) -> u32 {
        if self.index >= N {
            self.twist();
        }
        let mut y = self.mt[self.index];
        self.index += 1;
        y ^= y >> 11;
        y ^= (y << 7) & 0x9d2c_5680;
        y ^= (y << 15) & 0xefc6_0000;
        y ^= y >> 18;
        y
    }

    fn twist(&mut self) {
        const MAG01: [u32; 2] = [0, MATRIX_A];
        for kk in 0..(N - M) {
            let y = (self.mt[kk] & UPPER_MASK) | (self.mt[kk + 1] & LOWER_MASK);
            self.mt[kk] = self.mt[kk + M] ^ (y >> 1) ^ MAG01[(y & 1) as usize];
        }
        for kk in (N - M)..(N - 1) {
            let y = (self.mt[kk] & UPPER_MASK) | (self.mt[kk + 1] & LOWER_MASK);
            self.mt[kk] = self.mt[kk + M - N] ^ (y >> 1) ^ MAG01[(y & 1) as usize];
        }
        let y = (self.mt[N - 1] & UPPER_MASK) | (self.mt[0] & LOWER_MASK);
        self.mt[N - 1] = self.mt[M - 1] ^ (y >> 1) ^ MAG01[(y & 1) as usize];
        self.index = 0;
    }

    /// Equivalent to CPython `Random.random()` (`genrand_res53`).
    #[inline]
    pub fn random(&mut self) -> f64 {
        let a = self.next_u32() >> 5;
        let b = self.next_u32() >> 6;
        (a as f64 * 67_108_864.0 + b as f64) * (1.0 / 9_007_199_254_740_992.0)
    }

    /// Equivalent to CPython `Random.uniform(a, b)`.
    #[inline]
    pub fn uniform(&mut self, a: f64, b: f64) -> f64 {
        a + (b - a) * self.random()
    }

    /// Equivalent to CPython `Random.getrandbits(k)` for `k <= 32`.
    #[inline]
    pub fn getrandbits(&mut self, k: u32) -> u32 {
        if k == 0 {
            return 0;
        }
        self.next_u32() >> (32 - k)
    }

    /// Exact equivalent of CPython `Random._randbelow_with_getrandbits(n)` for `1 <= n <= u32::MAX`.
    #[inline]
    pub fn randbelow(&mut self, n: usize, k_bits: u32) -> usize {
        let mut r = self.getrandbits(k_bits) as usize;
        while r >= n {
            r = self.getrandbits(k_bits) as usize;
        }
        r
    }

    /// Exact equivalent of CPython `Random.gauss(0.0, 1.0)`.
    #[inline]
    pub fn gauss_std(&mut self) -> f64 {
        if let Some(z) = self.gauss_next.take() {
            return z;
        }
        let x2pi = self.random() * TAU;
        let g2rad = (-2.0 * (1.0 - self.random()).ln()).sqrt();
        let z = x2pi.cos() * g2rad;
        self.gauss_next = Some(x2pi.sin() * g2rad);
        z
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_cpython_seed_42() {
        let mut rng = PyMt19937::from_u64(42);
        // Reference values from CPython 3.12+ `random.Random(42)`:
        // random(): 0.6394267984578837, 0.025010755222666936
        let r0 = rng.random();
        let r1 = rng.random();
        assert!((r0 - 0.639_426_798_457_883_7).abs() < 1e-16, "r0={r0}");
        assert!((r1 - 0.025_010_755_222_666_936).abs() < 1e-16, "r1={r1}");
    }
}
