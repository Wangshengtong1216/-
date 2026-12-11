"""Live oscilloscope for a Raspberry Pi Pico and ILI9341 display."""
import machine
import time
from ili9341 import Display, color565
from xglcd_font import XglcdFont


SCREEN_WIDTH = 320
SCREEN_HEIGHT = 240

GRAPH_LEFT = 42
GRAPH_TOP = 43
GRAPH_WIDTH = 267
GRAPH_HEIGHT = 160
GRAPH_RIGHT = GRAPH_LEFT + GRAPH_WIDTH - 1
GRAPH_BOTTOM = GRAPH_TOP + GRAPH_HEIGHT - 1
VERTICAL_DIVISIONS = 8
HORIZONTAL_DIVISIONS = 10
SAMPLE_COUNT = GRAPH_WIDTH
CAPTURE_COUNT = SAMPLE_COUNT * 2
PRETRIGGER_SAMPLES = SAMPLE_COUNT // 10
TRIGGER_LEVEL = 32768

SAMPLE_INTERVALS_US = (100, 200, 500, 1000, 2000)
VOLTS_PER_DIVISION = (0.2, 0.4, 0.8)
ADC_REFERENCE = 3.3

BLACK = color565(0, 0, 0)
WHITE = color565(235, 240, 245)
GRID = color565(35, 54, 65)
MID_GRID = color565(55, 80, 90)
TRACE = color565(255, 220, 55)
ACCENT = color565(70, 220, 180)


def find_trigger(samples):
    """Return a rising-edge index, or None when no trigger edge was captured."""
    first = PRETRIGGER_SAMPLES
    last = len(samples) - SAMPLE_COUNT + PRETRIGGER_SAMPLES
    for index in range(first, last):
        if samples[index - 1] < TRIGGER_LEVEL <= samples[index]:
            return index
    return None


def select_trace(samples):
    """Choose a stable triggered window from a capture twice as long as the plot."""
    trigger_index = find_trigger(samples)
    if trigger_index is None:
        start = (len(samples) - SAMPLE_COUNT) // 2
    else:
        start = trigger_index - PRETRIGGER_SAMPLES
    return samples[start:start + SAMPLE_COUNT], trigger_index is not None


def sample_voltage(sample):
    return sample * ADC_REFERENCE / 65535


def sample_y(sample, volts_per_division):
    full_scale = volts_per_division * VERTICAL_DIVISIONS
    low_voltage = ADC_REFERENCE / 2 - full_scale / 2
    voltage = sample_voltage(sample)
    y = GRAPH_BOTTOM - int(
        (voltage - low_voltage) * GRAPH_HEIGHT / full_scale)
    return max(GRAPH_TOP, min(GRAPH_BOTTOM, y))


def estimate_frequency(samples, sample_interval_us):
    """Estimate frequency from the mean spacing of rising trigger crossings."""
    crossings = []
    for index in range(1, len(samples)):
        if samples[index - 1] < TRIGGER_LEVEL <= samples[index]:
            crossings.append(index)
    if len(crossings) < 2:
        return None

    periods = []
    for index in range(1, len(crossings)):
        periods.append(crossings[index] - crossings[index - 1])
    average_period = sum(periods) / len(periods)
    return 1000000 / (average_period * sample_interval_us)


def format_frequency(frequency):
    if frequency is None:
        return "---"
    if frequency >= 1000:
        return "{0}kHz".format(round(frequency / 1000, 1))
    return "{0}Hz".format(int(round(frequency)))


def format_time_division(sample_interval_us):
    milliseconds = (
        sample_interval_us * (SAMPLE_COUNT - 1) /
        (HORIZONTAL_DIVISIONS * 1000))
    return "{0}ms/div".format(round(milliseconds, 1))


def draw_grid(display, font, volts_per_division, sample_interval_us):
    display.fill_hrect(
        GRAPH_LEFT, GRAPH_TOP, GRAPH_WIDTH, GRAPH_HEIGHT, BLACK)

    for division in range(HORIZONTAL_DIVISIONS + 1):
        x = GRAPH_LEFT + division * (GRAPH_WIDTH - 1) // HORIZONTAL_DIVISIONS
        display.draw_vline(x, GRAPH_TOP, GRAPH_HEIGHT, GRID)

    for division in range(VERTICAL_DIVISIONS + 1):
        y = GRAPH_TOP + division * (GRAPH_HEIGHT - 1) // VERTICAL_DIVISIONS
        color = MID_GRID if division == VERTICAL_DIVISIONS // 2 else GRID
        display.draw_hline(GRAPH_LEFT, y, GRAPH_WIDTH, color)

    for division in range(0, VERTICAL_DIVISIONS + 1, 2):
        y = GRAPH_TOP + division * (GRAPH_HEIGHT - 1) // VERTICAL_DIVISIONS
        voltage = (
            ADC_REFERENCE / 2 +
            (VERTICAL_DIVISIONS / 2 - division) * volts_per_division)
        label = "{0:.1f}".format(voltage)
        display.draw_text(1, y - 4, label, font, WHITE)

    total_ms = sample_interval_us * (SAMPLE_COUNT - 1) / 1000
    for division in range(0, HORIZONTAL_DIVISIONS + 1, 2):
        x = GRAPH_LEFT + division * (GRAPH_WIDTH - 1) // HORIZONTAL_DIVISIONS
        label = str(round(total_ms * division / HORIZONTAL_DIVISIONS, 1))
        label_x = max(0, min(SCREEN_WIDTH - len(label) * 6, x - len(label) * 3))
        display.draw_text(label_x, GRAPH_BOTTOM + 5, label, font, WHITE)


def draw_trace(display, samples, volts_per_division):
    previous_y = sample_y(samples[0], volts_per_division)
    for index in range(1, SAMPLE_COUNT):
        x = GRAPH_LEFT + index
        y = sample_y(samples[index], volts_per_division)
        top = min(previous_y, y)
        display.draw_vline(x, top, abs(y - previous_y) + 1, TRACE)
        previous_y = y


def draw_screen(display, font, samples, is_triggered, running,
                timebase_index, volts_index):
    sample_interval_us = SAMPLE_INTERVALS_US[timebase_index]
    volts_per_division = VOLTS_PER_DIVISION[volts_index]
    minimum = min(samples)
    maximum = max(samples)
    peak_to_peak = sample_voltage(maximum - minimum)
    frequency = estimate_frequency(samples, sample_interval_us)

    display.fill_hrect(0, 0, SCREEN_WIDTH, 40, BLACK)
    display.draw_text(2, 2, "PICO SCOPE  GP26", font, ACCENT)
    state = "RUN" if running else "HOLD"
    trigger_state = "TRIG" if is_triggered else "AUTO"
    status = "{0} {1} {2:.1f}V/div {3}".format(
        state, format_time_division(sample_interval_us),
        volts_per_division, trigger_state)
    display.draw_text(2, 15, status, font, WHITE)
    measurements = "Vpp {0:.2f}V  F {1}".format(
        peak_to_peak, format_frequency(frequency))
    display.draw_text(2, 28, measurements, font, WHITE)

    draw_grid(display, font, volts_per_division, sample_interval_us)
    draw_trace(display, samples, volts_per_division)
    display.draw_text(2, 230, "GP6 RUN/HOLD  GP7 TIME  GP8 SCALE", font, ACCENT)


def poll_buttons(buttons, raw_states, stable_states, changed_at):
    """Debounce buttons and return indices pressed since the last poll."""
    pressed = []
    now = time.ticks_ms()
    for index in range(len(buttons)):
        raw_state = buttons[index].value()
        if raw_state != raw_states[index]:
            raw_states[index] = raw_state
            changed_at[index] = now
        elif (raw_state != stable_states[index] and
              time.ticks_diff(now, changed_at[index]) >= 30):
            stable_states[index] = raw_state
            if raw_state == 0:
                pressed.append(index)
    return pressed


def apply_button(button, running, timebase_index, volts_index):
    if button == 0:
        running = not running
    elif button == 1:
        timebase_index = (timebase_index + 1) % len(SAMPLE_INTERVALS_US)
    else:
        volts_index = (volts_index + 1) % len(VOLTS_PER_DIVISION)
    return running, timebase_index, volts_index


def main():
    spi = machine.SPI(
        0, baudrate=31250000, polarity=1, phase=1, bits=8,
        firstbit=machine.SPI.MSB, sck=machine.Pin(2),
        mosi=machine.Pin(3), miso=machine.Pin(4))
    display = Display(
        spi, dc=machine.Pin(1), cs=machine.Pin(5), rst=machine.Pin(0),
        width=SCREEN_WIDTH, height=SCREEN_HEIGHT, rotation=90)
    font = XglcdFont("fonts/FixedFont5x8.c", 5, 8)

    buttons = [
        machine.Pin(6, machine.Pin.IN, machine.Pin.PULL_UP),
        machine.Pin(7, machine.Pin.IN, machine.Pin.PULL_UP),
        machine.Pin(8, machine.Pin.IN, machine.Pin.PULL_UP),
    ]
    adc = machine.ADC(26)
    raw_states = [1, 1, 1]
    stable_states = [1, 1, 1]
    changed_at = [time.ticks_ms(), time.ticks_ms(), time.ticks_ms()]

    running = True
    redraw = True
    timebase_index = 2
    volts_index = 1
    samples = [32768] * SAMPLE_COUNT
    triggered = False

    try:
        while True:
            for button in poll_buttons(
                    buttons, raw_states, stable_states, changed_at):
                running, timebase_index, volts_index = apply_button(
                    button, running, timebase_index, volts_index)
                redraw = True

            if running:
                interval_us = SAMPLE_INTERVALS_US[timebase_index]
                capture = [0] * CAPTURE_COUNT
                next_sample = time.ticks_us()
                interrupted = False
                for index in range(CAPTURE_COUNT):
                    capture[index] = adc.read_u16()
                    next_sample = time.ticks_add(next_sample, interval_us)
                    remaining = time.ticks_diff(next_sample, time.ticks_us())
                    if remaining > 0:
                        time.sleep_us(remaining)
                    if index % 16 == 0:
                        pressed = poll_buttons(
                            buttons, raw_states, stable_states, changed_at)
                        if pressed:
                            for button in pressed:
                                running, timebase_index, volts_index = (
                                    apply_button(
                                        button, running,
                                        timebase_index, volts_index))
                            interrupted = True
                            redraw = True
                            break
                if not interrupted:
                    samples, triggered = select_trace(capture)
                    redraw = True

            if redraw:
                draw_screen(
                    display, font, samples, triggered, running,
                    timebase_index, volts_index)
                redraw = False
            elif not running:
                time.sleep_ms(20)
    except KeyboardInterrupt:
        pass
    finally:
        display.cleanup()


if __name__ == "__main__":
    main()
