//! Neutral stitch model shared by every writer and reader.

use serde::{Deserialize, Serialize};

/// One machine command. Coordinates use 0.1 mm units (PES/PEC native).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Command {
    Stitch,
    Jump,
    ColorChange,
    End,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct Stitch {
    pub x: i32,
    pub y: i32,
    pub command: Command,
}

#[allow(clippy::self_named_constructors)]
impl Stitch {
    pub fn stitch(x: i32, y: i32) -> Self {
        Self {
            x,
            y,
            command: Command::Stitch,
        }
    }
    pub fn jump(x: i32, y: i32) -> Self {
        Self {
            x,
            y,
            command: Command::Jump,
        }
    }
    pub fn color_change(x: i32, y: i32) -> Self {
        Self {
            x,
            y,
            command: Command::ColorChange,
        }
    }
    pub fn end(x: i32, y: i32) -> Self {
        Self {
            x,
            y,
            command: Command::End,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Thread {
    pub rgb: (u8, u8, u8),
    pub description: String,
}

impl Thread {
    pub fn new(r: u8, g: u8, b: u8, description: impl Into<String>) -> Self {
        Self {
            rgb: (r, g, b),
            description: description.into(),
        }
    }
}

/// A complete, colour-segmented design.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Pattern {
    pub name: String,
    pub stitches: Vec<Stitch>,
    pub threads: Vec<Thread>,
}

impl Pattern {
    pub fn new(name: impl Into<String>) -> Self {
        Self {
            name: name.into(),
            stitches: Vec::new(),
            threads: Vec::new(),
        }
    }

    /// Bounding box as (left, top, right, bottom), or None when nothing is stitched.
    pub fn bounds(&self) -> Option<(i32, i32, i32, i32)> {
        let mut iter = self
            .stitches
            .iter()
            .filter(|s| matches!(s.command, Command::Stitch | Command::Jump));
        let first = iter.next()?;
        let (mut l, mut t, mut r, mut b) = (first.x, first.y, first.x, first.y);
        for s in iter {
            l = l.min(s.x);
            t = t.min(s.y);
            r = r.max(s.x);
            b = b.max(s.y);
        }
        Some((l, t, r, b))
    }

    pub fn stitch_count(&self) -> usize {
        self.stitches
            .iter()
            .filter(|s| s.command == Command::Stitch)
            .count()
    }

    pub fn color_change_count(&self) -> usize {
        self.stitches
            .iter()
            .filter(|s| s.command == Command::ColorChange)
            .count()
    }

    /// Physical size in millimetres.
    pub fn size_mm(&self) -> (f64, f64) {
        match self.bounds() {
            Some((l, t, r, b)) => ((r - l) as f64 / 10.0, (b - t) as f64 / 10.0),
            None => (0.0, 0.0),
        }
    }

    /// Drop zero-length duplicates and split jumps longer than max_jump_mm.
    pub fn sanitize(&mut self, max_jump_mm: f64) {
        let limit = (max_jump_mm * 10.0).round() as i32;
        if limit <= 0 {
            return;
        }
        let mut out: Vec<Stitch> = Vec::with_capacity(self.stitches.len());
        let mut last: Option<Stitch> = None;
        for s in std::mem::take(&mut self.stitches) {
            if let Some(prev) = last {
                if prev.x == s.x && prev.y == s.y && s.command != Command::End {
                    continue;
                }
            }
            // The head of the pattern travels from the machine origin, so it needs
            // splitting as well. Machines reject any single step longer than the
            // limit, whether the source called it a stitch or a jump.
            let prev = last.unwrap_or(Stitch::jump(0, 0));
            let (dx, dy) = (s.x - prev.x, s.y - prev.y);
            if dx.abs() > limit || dy.abs() > limit {
                let steps = ((dx.abs().max(dy.abs()) as f64) / limit as f64).ceil() as i32;
                for i in 1..steps {
                    out.push(Stitch::jump(
                        prev.x + dx * i / steps,
                        prev.y + dy * i / steps,
                    ));
                }
            }
            out.push(s);
            last = Some(s);
        }
        self.stitches = out;
    }
}
