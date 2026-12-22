//! The drawings: a line over the last two minutes, and a bar per
//! processor core. One hue, the theme's accent; the text beside them
//! carries the values, and the line shows them under the pointer too.

use std::collections::VecDeque;

use cosmic::{
    Renderer, Theme,
    iced::{Color, Point, Rectangle, Size, alignment::Vertical, core::text::Alignment, mouse, widget::Action},
    widget::canvas::{self, Event, Frame, Geometry, LineCap, LineJoin, Path, Stroke},
};

use crate::words::{number, percent, rate, tr};

/// Samples kept: two minutes at one every two seconds.
pub const KEPT: usize = 60;
pub const EVERY: u64 = 2;

/// None: not measured then (the card slept).
pub type History = VecDeque<Option<f32>>;

pub fn push(history: &mut History, value: Option<f32>) {
    if history.len() >= KEPT {
        history.pop_front();
    }
    history.push_back(value);
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Scale {
    /// Always 0 to 100.
    Percent,
    /// Bytes per second, up to the next round number.
    Rate,
}

impl Scale {
    fn top(self, history: &History) -> f32 {
        match self {
            Scale::Percent => 100.0,
            Scale::Rate => {
                let max = history.iter().flatten().fold(0.0f32, |a, b| a.max(*b));
                nice(max.max(100_000.0))
            }
        }
    }

    fn label(self, value: f32) -> String {
        match self {
            Scale::Percent => percent(value),
            Scale::Rate => rate(f64::from(value)),
        }
    }
}

/// The next 1, 2 or 5 times a power of ten.
fn nice(value: f32) -> f32 {
    let power = 10f32.powf(value.log10().floor());
    [1.0, 2.0, 5.0, 10.0].iter().map(|m| m * power).find(|t| *t >= value * 0.999).unwrap_or(value)
}

fn faded(color: Color, alpha: f32) -> Color {
    Color { a: color.a * alpha, ..color }
}

pub struct Line<'a> {
    pub history: &'a History,
    pub scale: Scale,
    /// Small, in a card: no axis and no pointer.
    pub small: bool,
}

const AXIS: f32 = 18.0;

impl Line<'_> {
    fn plot(&self, size: Size) -> Rectangle {
        if self.small {
            Rectangle::new(Point::new(0.0, 2.0), Size::new(size.width, size.height - 3.0))
        } else {
            Rectangle::new(Point::new(0.0, AXIS), Size::new(size.width, size.height - 2.0 * AXIS))
        }
    }

    fn x(&self, plot: Rectangle, i: usize) -> f32 {
        // The newest sample is at the right edge.
        let back = self.history.len() - 1 - i;
        plot.x + plot.width * (1.0 - back as f32 / (KEPT - 1) as f32)
    }

    /// The sample nearest to the pointer.
    fn nearest(&self, plot: Rectangle, x: f32) -> Option<usize> {
        let back = ((1.0 - (x - plot.x) / plot.width) * (KEPT - 1) as f32).round();
        (self.history.len() as f32 - 1.0 - back >= 0.0 && back >= 0.0)
            .then(|| self.history.len() - 1 - back as usize)
    }
}

impl<Message> canvas::Program<Message, Theme, Renderer> for Line<'_> {
    /// The pointer was over the drawing at the last event.
    type State = bool;

    fn update(
        &self, over: &mut bool, event: &Event, bounds: Rectangle, cursor: mouse::Cursor,
    ) -> Option<Action<Message>> {
        if self.small || !matches!(event, Event::Mouse(_)) {
            return None;
        }
        let was = std::mem::replace(over, cursor.is_over(bounds));
        (was || *over).then(Action::request_redraw)
    }

    fn draw(
        &self, _over: &bool, renderer: &Renderer, theme: &Theme, bounds: Rectangle, cursor: mouse::Cursor,
    ) -> Vec<Geometry> {
        let cosmic = theme.cosmic();
        let accent: Color = cosmic.accent_color().into();
        let ink: Color = cosmic.on_bg_component_color().into();
        let plot = self.plot(bounds.size());
        let top = self.scale.top(self.history);
        let y = |v: f32| plot.y + plot.height * (1.0 - (v / top).clamp(0.0, 1.0));

        let write = |frame: &mut Frame, s: String, at: Point, x: Alignment, v: Vertical, strong: bool| {
            frame.fill_text(canvas::Text {
                content: s,
                position: at,
                color: faded(ink, if strong { 1.0 } else { 0.7 }),
                size: 12.0.into(),
                align_x: x,
                align_y: v,
                ..Default::default()
            });
        };

        // Through a cache, new each time, so that the whole drawing is painted
        // again: iced's software renderer works out what has changed from the
        // paths without their width, and would cut the line's edges.
        let geometry = canvas::Cache::new().draw(renderer, bounds.size(), |frame| {
            let grid = Stroke::default().with_width(1.0).with_color(faded(ink, 0.12));
            if self.small {
                frame.stroke(&Path::line(Point::new(0.0, y(0.0)), Point::new(plot.width, y(0.0))), grid);
            } else {
                for part in [0.0, 0.5, 1.0] {
                    let gy = y(top * part);
                    frame.stroke(&Path::line(Point::new(0.0, gy), Point::new(plot.width, gy)), grid);
                }
                let below = plot.y + plot.height + 3.0;
                write(frame, tr("2 min sedan", "2 min ago").into(), Point::new(0.0, below), Alignment::Left, Vertical::Top, false);
                write(frame, tr("nu", "now").into(), Point::new(plot.width, below), Alignment::Right, Vertical::Top, false);
            }

            // One stroke and one wash per unbroken stretch.
            let mut runs: Vec<Vec<Point>> = vec![Vec::new()];
            for (i, v) in self.history.iter().enumerate() {
                match v.filter(|v| v.is_finite()) {
                    Some(v) => runs.last_mut().unwrap().push(Point::new(self.x(plot, i), y(v))),
                    None => runs.push(Vec::new()),
                }
            }
            for run in runs.iter().filter(|r| r.len() > 1) {
                let line = Path::new(|p| {
                    p.move_to(run[0]);
                    run[1..].iter().for_each(|q| p.line_to(*q));
                });
                let wash = Path::new(|p| {
                    p.move_to(Point::new(run[0].x, y(0.0)));
                    run.iter().for_each(|q| p.line_to(*q));
                    p.line_to(Point::new(run[run.len() - 1].x, y(0.0)));
                    p.close();
                });
                frame.fill(&wash, faded(accent, 0.12));
                frame.stroke(&line, Stroke {
                    line_cap: LineCap::Round,
                    line_join: LineJoin::Round,
                    ..Stroke::default().with_width(2.0).with_color(accent)
                });
            }

            let hovered = (!self.small)
                .then(|| cursor.position_in(bounds))
                .flatten()
                .and_then(|p| self.nearest(plot, p.x))
                .and_then(|i| Some((i, self.history[i]?)));
            if let Some((i, v)) = hovered {
                let x = self.x(plot, i);
                frame.stroke(
                    &Path::line(Point::new(x, plot.y), Point::new(x, plot.y + plot.height)),
                    Stroke::default().with_width(1.0).with_color(faded(ink, 0.5)),
                );
                let dot = Point::new(x, y(v));
                frame.fill(&Path::circle(dot, 6.0), Color::from(cosmic.bg_component_color()));
                frame.fill(&Path::circle(dot, 4.0), accent);
                let ago = (self.history.len() - 1 - i) as u64 * EVERY;
                let when = match ago {
                    0 => tr("nu", "now").to_string(),
                    s if crate::words::sv() => format!("för {s} s sedan"),
                    s => format!("{s} s ago"),
                };
                // The line above the plot is free for it, so nothing is covered.
                let align = if x > plot.width * 0.7 { Alignment::Right } else { Alignment::Left };
                write(frame, format!("{}  {when}", self.scale.label(v)), Point::new(x, plot.y - 3.0), align, Vertical::Bottom, true);
            } else if !self.small {
                write(frame, self.scale.label(top), Point::new(0.0, plot.y - 3.0), Alignment::Left, Vertical::Bottom, false);
            }
        });
        vec![geometry]
    }
}

/// One bar per core, from 0 to 100 percent.
pub struct Cores<'a>(pub &'a [f32]);

impl<Message> canvas::Program<Message, Theme, Renderer> for Cores<'_> {
    type State = ();

    fn draw(
        &self, _: &(), renderer: &Renderer, theme: &Theme, bounds: Rectangle, _: mouse::Cursor,
    ) -> Vec<Geometry> {
        let cosmic = theme.cosmic();
        let accent: Color = cosmic.accent_color().into();
        let ink: Color = cosmic.on_bg_component_color().into();
        let mut frame = Frame::new(renderer, bounds.size());
        let n = self.0.len().max(1) as f32;
        let height = bounds.height - AXIS;
        let step = bounds.width / n;
        let width = (step - 4.0).clamp(2.0, 24.0);
        for (i, v) in self.0.iter().enumerate() {
            let x = step * i as f32 + (step - width) / 2.0;
            let bar = |h: f32| Path::rounded_rectangle(
                Point::new(x, height - h), Size::new(width, h), (h / 2.0).min(4.0).into(),
            );
            frame.fill(&bar(height), faded(ink, 0.08));
            let h = height * (v / 100.0).clamp(0.0, 1.0);
            if h >= 1.0 {
                frame.fill(&bar(h), accent);
            }
            frame.fill_text(canvas::Text {
                content: number((i + 1) as f64, 0),
                position: Point::new(x + width / 2.0, height + 3.0),
                color: faded(ink, 0.7),
                size: 12.0.into(),
                align_x: Alignment::Center,
                align_y: Vertical::Top,
                ..Default::default()
            });
        }
        vec![frame.into_geometry()]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keeps_two_minutes() {
        let mut h = History::new();
        for i in 0..100 {
            push(&mut h, Some(i as f32));
        }
        assert_eq!(h.len(), KEPT);
        assert_eq!(h.back(), Some(&Some(99.0)));
        assert_eq!(h.front(), Some(&Some(40.0)));
    }

    #[test]
    fn round_tops() {
        assert_eq!(nice(100_000.0), 100_000.0);
        assert_eq!(nice(130_000.0), 200_000.0);
        assert_eq!(nice(4_100_000.0), 5_000_000.0);
        assert_eq!(nice(7_000_000.0), 10_000_000.0);
    }

    #[test]
    fn the_sample_under_the_pointer() {
        let h: History = (0..10).map(|i| Some(i as f32)).collect();
        let line = Line { history: &h, scale: Scale::Percent, small: false };
        let plot = line.plot(Size::new(590.0, 136.0));
        assert_eq!(line.nearest(plot, 590.0), Some(9));
        assert_eq!(line.nearest(plot, 581.0), Some(8));
        assert_eq!(line.nearest(plot, 100.0), None);
        assert!((line.x(plot, 9) - 590.0).abs() < 0.01);
    }
}
