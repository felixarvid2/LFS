//! Each program's colours: the ones its maker chose, or one from the icon.

use cosmic::iced::Color;

pub type Rgb = [u8; 3];

/// "#1c71d8" or "#abc".
pub fn parse(s: &str) -> Option<Rgb> {
    let h = s.trim().strip_prefix('#')?;
    if !h.is_ascii() {
        return None;
    }
    let full: String = match h.len() {
        3 => h.chars().flat_map(|c| [c, c]).collect(),
        // Some have an alpha at the end.
        6 | 8 => h[..6].to_string(),
        _ => return None,
    };
    let n = u32::from_str_radix(&full, 16).ok()?;
    Some([(n >> 16) as u8, (n >> 8) as u8, n as u8])
}

fn hsl([r, g, b]: Rgb) -> (f32, f32, f32) {
    let [r, g, b] = [r, g, b].map(|c| f32::from(c) / 255.0);
    let (max, min) = (r.max(g).max(b), r.min(g).min(b));
    let (l, d) = ((max + min) / 2.0, max - min);
    if d < 1e-4 {
        return (0.0, 0.0, l);
    }
    let s = d / (1.0 - (2.0 * l - 1.0).abs()).max(1e-4);
    let h = if max == r {
        ((g - b) / d).rem_euclid(6.0)
    } else if max == g {
        (b - r) / d + 2.0
    } else {
        (r - g) / d + 4.0
    };
    (h * 60.0, s.min(1.0), l)
}

fn rgb(h: f32, s: f32, l: f32) -> Rgb {
    let c = (1.0 - (2.0 * l - 1.0).abs()) * s;
    let x = c * (1.0 - ((h / 60.0).rem_euclid(2.0) - 1.0).abs());
    let (r, g, b) = match (h.rem_euclid(360.0) / 60.0) as u32 {
        0 => (c, x, 0.0),
        1 => (x, c, 0.0),
        2 => (0.0, c, x),
        3 => (0.0, x, c),
        4 => (x, 0.0, c),
        _ => (c, 0.0, x),
    };
    let m = l - c / 2.0;
    [r, g, b].map(|v| ((v + m).clamp(0.0, 1.0) * 255.0).round() as u8)
}

fn luminance(c: Rgb) -> f32 {
    let [r, g, b] = c.map(|v| {
        let v = f32::from(v) / 255.0;
        if v <= 0.040_45 { v / 12.92 } else { ((v + 0.055) / 1.055).powf(2.4) }
    });
    0.2126 * r + 0.7152 * g + 0.0722 * b
}

/// WCAG's contrast, 1 to 21.
pub fn contrast(a: Rgb, b: Rgb) -> f32 {
    let (a, b) = (luminance(a), luminance(b));
    (a.max(b) + 0.05) / (a.min(b) + 0.05)
}

const LIGHT: Rgb = [255, 255, 255];
const DARK: Rgb = [24, 24, 27];
/// Text on a banner is always at least this readable (WCAG AA).
const READABLE: f32 = 4.5;

/// A banner: from one colour to another, and the text on it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Look {
    pub from: Rgb,
    pub to: Rgb,
    pub ink: Rgb,
}

impl Look {
    /// Any colour becomes a banner that text can be read on.
    pub fn new(c: Rgb) -> Self {
        let ink = if contrast(c, LIGHT) >= contrast(c, DARK) { LIGHT } else { DARK };
        // Away from the text's colour, never towards it.
        let step = if ink == LIGHT { -0.02 } else { 0.02 };
        let (h, s, mut l) = hsl(c);
        let mut from = c;
        while contrast(from, ink) < READABLE && (0.0..=1.0).contains(&l) {
            l += step;
            from = rgb(h, s, l.clamp(0.0, 1.0));
        }
        let to = rgb(h + 24.0, s, (l + step * 5.0).clamp(0.04, 0.97));
        let to = if contrast(to, ink) >= READABLE { to } else { from };
        Self { from, to, ink }
    }

    /// Is it something dark that things lie on?
    pub fn is_dark(self) -> bool {
        self.ink == LIGHT
    }

    /// From the icon's colour: calm and dark, or calm and light.
    pub fn quiet(c: Rgb, dark: bool) -> Self {
        let (h, s, _) = hsl(c);
        let s = if s < 0.08 { s } else { s.clamp(0.3, 0.6) };
        Self::new(if dark { rgb(h, s, 0.24) } else { rgb(h, s, 0.84) })
    }
}

pub fn iced(c: Rgb) -> Color {
    Color::from_rgb8(c[0], c[1], c[2])
}

/// An icon in one tone only, as those made for a panel: true for a dark one,
/// which cannot be seen on something dark, and false for a light one.
pub fn one_tone(rgba: &[u8]) -> Option<bool> {
    let (mut dark, mut light, mut solid) = (0, 0, 0);
    let pixels = rgba.as_chunks::<4>().0;
    for p in pixels.iter().filter(|p| p[3] >= 128) {
        solid += 1;
        let l = luminance([p[0], p[1], p[2]]);
        dark += usize::from(l < 0.06);
        light += usize::from(l > 0.75);
    }
    // One that fills its square has its own background.
    if solid == 0 || solid * 10 > pixels.len() * 8 {
        return None;
    }
    let most = |n: usize| n * 20 >= solid * 19;
    if most(dark) { Some(true) } else if most(light) { Some(false) } else { None }
}

/// The colour an icon is remembered by: the hue most of its clear colours
/// have. None for one in black, white and grey.
pub fn of_picture(rgba: &[u8]) -> Option<Rgb> {
    const HUES: usize = 18;
    let mut bins = [(0.0_f32, [0.0_f32; 3]); HUES];
    let mut all = 0.0;
    for p in rgba.as_chunks::<4>().0 {
        if p[3] < 128 {
            continue;
        }
        all += 1.0;
        let c = [p[0], p[1], p[2]];
        let (h, s, l) = hsl(c);
        // Neither the grey nor what is nearly black or white.
        let weight = s * (1.0 - (2.0 * l - 1.0).abs());
        if weight < 0.12 {
            continue;
        }
        let bin = &mut bins[(h / 360.0 * HUES as f32) as usize % HUES];
        bin.0 += weight;
        for i in 0..3 {
            bin.1[i] += weight * f32::from(c[i]);
        }
    }
    let best = bins.iter().max_by(|a, b| a.0.total_cmp(&b.0))?;
    (all > 0.0 && best.0 / all > 0.01).then(|| best.1.map(|v| (v / best.0).round() as u8))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn icons_in_one_tone() {
        let icon = |c: Rgb| -> Vec<u8> {
            (0..100).flat_map(|i| [c[0], c[1], c[2], if i % 2 == 0 { 255 } else { 0 }]).collect()
        };
        assert_eq!(one_tone(&icon([20, 20, 25])), Some(true));
        assert_eq!(one_tone(&icon([250, 250, 250])), Some(false));
        assert_eq!(one_tone(&icon([200, 40, 40])), None);
        // A black square is a picture of its own.
        assert_eq!(one_tone(&[0, 0, 0, 255].repeat(50)), None);
        assert_eq!(one_tone(&[]), None);
    }

    #[test]
    fn written_colours() {
        assert_eq!(parse("#1c71d8"), Some([0x1c, 0x71, 0xd8]));
        assert_eq!(parse(" #fff "), Some([255, 255, 255]));
        assert_eq!(parse("#11223344"), Some([0x11, 0x22, 0x33]));
        assert_eq!(parse("red"), None);
        assert_eq!(parse("#12"), None);
        assert_eq!(parse("#åäöåä"), None);
    }

    #[test]
    fn there_and_back() {
        for c in [[28, 113, 216], [255, 0, 0], [10, 200, 90], [128, 128, 128], [0, 0, 0]] {
            let (h, s, l) = hsl(c);
            let back = rgb(h, s, l);
            for i in 0..3 {
                assert!(c[i].abs_diff(back[i]) <= 1, "{c:?} {back:?}");
            }
        }
    }

    #[test]
    fn text_can_be_read_on_every_banner() {
        for r in (0..=255).step_by(17) {
            for g in (0..=255).step_by(17) {
                for b in (0..=255).step_by(17) {
                    let c = [r as u8, g as u8, b as u8];
                    for look in [Look::new(c), Look::quiet(c, true), Look::quiet(c, false)] {
                        assert!(contrast(look.from, look.ink) >= READABLE, "{c:?} {look:?}");
                        assert!(contrast(look.to, look.ink) >= READABLE, "{c:?} {look:?}");
                    }
                }
            }
        }
    }

    #[test]
    fn the_icons_colour() {
        let mut p = Vec::new();
        for _ in 0..60 { p.extend([255, 255, 255, 255]); }
        for _ in 0..30 { p.extend([220, 40, 30, 255]); }
        for _ in 0..10 { p.extend([20, 40, 230, 255]); }
        for _ in 0..90 { p.extend([0, 255, 0, 0]); }
        assert_eq!(of_picture(&p), Some([220, 40, 30]));
        assert_eq!(of_picture(&[90, 90, 90, 255]), None);
        assert_eq!(of_picture(&[]), None);
    }
}
