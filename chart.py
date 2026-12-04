"""Draw the rolling chart on screen or to a PNG surface."""

from math import ceil, floor, log10
import statistics

import cairo


def number(value):
    return f"{value:.6g}"


def text(context, content, x, y, align=0):
    extents = context.text_extents(content)
    context.move_to(x - (extents.width * align) - extents.x_bearing, y)
    context.show_text(content)


def scale(low, high):
    spread = high - low or max(abs(high) * 0.02, 1e-12)
    exponent = 10 ** floor(log10(spread / 4))
    step = next(factor * exponent for factor in (1, 2, 2.5, 5, 10)
                if factor * exponent >= spread / 4)
    bottom = floor((low - spread * 0.08) / step) * step
    top = ceil((high + spread * 0.08) / step) * step
    return bottom, top, step


def traces(history, latest, seconds):
    """Use the selected function and split AC/DC and out-of-range intervals."""
    by_component = {"AC": [], "DC": []} if latest.reading.component else {"": []}
    minimum = latest.time - seconds
    for entry in history:
        if entry is None or entry.time < minimum or entry.reading.series != latest.reading.series:
            for points in by_component.values():
                if points and points[-1] is not None:
                    points.append(None)
            continue
        reading = entry.reading
        points = by_component[reading.component]
        if reading.base_value is None:
            if points and points[-1] is not None:
                points.append(None)
        else:
            points.append((entry.time - latest.time, float(reading.base_value)))
    return by_component


def summarize(points):
    values = [point[1] for point in points if point is not None]
    return (min(values), statistics.fmean(values), max(values)) if values else None


def draw(context, width, height, latest, latest_traces, seconds, dark=False):
    foreground = (0.78, 0.82, 0.87) if dark else (0.29, 0.34, 0.42)
    grid = (0.27, 0.31, 0.37) if dark else (0.88, 0.9, 0.93)
    colors = ((0.27, 0.7, 0.9), (0.96, 0.65, 0.24)) if dark else (
        (0.07, 0.44, 0.69), (0.67, 0.34, 0.06),
    )
    context.select_font_face("sans-serif")
    context.set_font_size(12)
    context.set_source_rgb(*foreground)
    values = [point[1] for points in latest_traces.values() for point in points if point is not None]
    if not values:
        text(context, "Waiting for numeric readings", width / 2, height / 2, 0.5)
        return

    left, right, top, bottom = 79, width - 21, 34, height - 37
    low, high, step = scale(min(values), max(values))

    def y(value):
        return bottom - (value - low) * (bottom - top) / (high - low)

    for index in range(round((high - low) / step) + 1):
        value = low + index * step
        line = round(y(value)) + 0.5
        context.set_source_rgb(*grid)
        context.set_line_width(1)
        context.move_to(left, line)
        context.line_to(right, line)
        context.stroke()
        context.set_source_rgb(*foreground)
        text(context, number(value if abs(value) > step / 100 else 0), left - 9, line + 4, 1)

    for index in range(6):
        fraction = index / 5
        x = left + fraction * (right - left)
        context.set_source_rgb(*grid)
        context.move_to(x, top)
        context.line_to(x, bottom)
        context.stroke()
        context.set_source_rgb(*foreground)
        text(context, f"{round(seconds * (fraction - 1))} s", x, bottom + 22, 0.5)

    text(context, latest.reading.base_unit, left - 9, 18, 1)
    for index, (component, points) in enumerate(latest_traces.items()):
        context.set_source_rgb(*colors[index])
        if component:
            text(context, component, right - (1 - index) * 33, 18, 1)
        context.set_line_width(2)
        context.set_line_cap(cairo.LINE_CAP_ROUND)
        current = False
        last = None
        for point in points:
            if point is None:
                current = False
                continue
            elapsed, value = point
            x = right + elapsed * (right - left) / seconds
            last = (x, y(value))
            if current:
                context.line_to(*last)
            else:
                context.move_to(*last)
                context.rel_line_to(0.01, 0)
            current = True
        context.stroke()
        if last is not None:
            context.arc(*last, 3, 0, 6.284)
            context.fill()
