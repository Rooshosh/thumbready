# thumbready

Check a website with real touches in real iOS Safari.

![A finger drags the page sideways, then taps a button that an invisible badge covers, then taps a field and Safari zooms in](https://raw.githubusercontent.com/Rooshosh/thumbready/main/docs/demo.gif)

That is one real check, with the waiting cut out and circles drawn where the touches landed. It ends like this:

```console
$ thumbready check http://localhost:3000

“Marlow Bakery” at http://localhost:3000/
3 problems: 5 controls touched, keyboard opened in 2 fields

✗ The page slides sideways
  Dragging a finger to the left moved the page 58 px. The content is 460 px wide
  on a 402 px screen; what sticks out: div.prices.

✗ 1 control cannot be tapped: something is on top
  A touch aimed at button.order “Order for tomorrow” landed on div.badge instead.

✗ Safari zooms in when you tap 2 fields
  Tapping input[name="name"], input[name="email"] zoomed the page to 1.14×, and
  it stays zoomed. The text there is 14 px.
```

Each problem comes with a fix and a screenshot from the moment it happened:

![Part of a report: the order button, with the invisible badge that takes its touches outlined](https://raw.githubusercontent.com/Rooshosh/thumbready/main/docs/report.png)

A resized desktop browser cannot show you this. It has no software keyboard, no address bar floating over the
page, and no zoom when a field's text is under 16 px. thumbready starts an iPhone simulator in the background,
opens the page in Safari and puts a finger on it.

thumbready was first published on 27 December 2026. It is a rewrite of a tool my coding agents have used since
November to check the websites I make.

## Install

You need a Mac with Xcode 27 or later and an iOS simulator (`xcodebuild -downloadPlatform iOS`), and Python 3.9 or later.

```sh
uv tool install thumbready    # or: pipx install thumbready
thumbready check https://example.com
```

The first run downloads [AXe](https://github.com/cameroncooke/AXe) (25 MB, checksum verified), which delivers
the touches, and creates a simulator of its own, so yours are left alone. No Appium, no WebDriver, no
administrator password. The simulator has no window and does not take over your screen.

## What it checks

| | How it finds out |
|---|---|
| **The page slides sideways** | Drags a finger across it and sees whether it moved |
| **Something covers a control** | Touches links and buttons, and sees what was hit. A miss is tried again, mid-screen, before it counts |
| **A control is under Safari's own bar** | Compares the page with Safari's toolbar after scrolling as far as the page goes. Typical of `100vh` layouts |
| **Tapping a field zooms the page** | Taps it and reads the zoom |
| **You cannot see what you type** | Opens the keyboard in each field and measures what is left of the screen |
| **The phone gets a shrunken desktop page** | Reads the width Safari laid the page out at |
| **The end of a field is cut off** | Compares each field with the panel around it. Typical of date fields |
| **The page opens in the wrong place** | Opens it in a Safari that has just started, and once more if it is not at the top |
| The keyboard does not open | Taps the field twice and waits. A note, or a problem if it opens in no field at all |
| Controls under 24 px | Measures them, and leaves out those where a finger beside them counts too. A note, never a failure |

`check` exits with 1 when it finds a problem and 0 when it does not, and writes `index.html` and `report.json`.
A control that does not answer a touch is reported as a problem too, never passed over.

**Touching is not clicking.** While it touches the controls, thumbready keeps the page from hearing about it:
links do not open and nothing is submitted. Fields do get focus, but nothing is typed in them.

## A cookie banner is in the way

Then it is in your visitors' way too, and the report says so: as a note when it lies along an edge, as a problem when it
keeps people from the rest of the page. To check the page behind it, close it first:

```sh
echo 'tap text=accept' > banner.steps
thumbready check https://example.com --before banner.steps
```

Every check starts as a first visit, with no cookies. Use `tap label=Accept` when the banner lives in an iframe.

## Use a page step by step

Put one step per line in a file, here `order.steps`:

```
open http://localhost:3000
tap text=order for tomorrow
tap input[name=email]
type ase@example.com
expect document.activeElement.value === 'ase@example.com'
shot email.png
```

Then `thumbready run order.steps`. `tap` scrolls with a finger first, and `type` presses the keys of the
software keyboard. `thumbready run --help` lists the steps.

`thumbready up` keeps the simulator running between commands, and `thumbready down` stops it. Once it is up,
our small test pages take 10 to 45 seconds to check. The first start of a new simulator can take a minute or two.
`--device "iPhone Air"` picks another phone.

## For coding agents

```sh
npx skills add Rooshosh/thumbready
```

This installs [a short skill](https://github.com/Rooshosh/thumbready/blob/main/skills/thumbready/SKILL.md) that teaches an agent when to check a page and how to read the result. Or copy the folder
into `.claude/skills/` yourself, for Grok Build or Claude Code. Then ask: "Does this page work on an iPhone? Fix what doesn't."

## In CI

Use a Mac of your own if you can. On GitHub's hosted Macs (`runs-on: xcode-27`) it works on some days and not on others: the simulator
can hang there, or touches are cut off halfway. The same version passed all our Safari tests there one morning and failed two of
eight a few hours later. An exit code of 2 means that the check could not be carried out, and says nothing about the page.

Here, [the unit tests](https://github.com/Rooshosh/thumbready/actions/workflows/test.yml) run on every push. The [tests in Safari](https://github.com/Rooshosh/thumbready/blob/main/tests/test_safari.py) open pages with known faults and
expect exactly those. We run them on our own Mac before each release, and [by hand on GitHub's](https://github.com/Rooshosh/thumbready/actions/workflows/safari.yml).

## Limits

- A simulator has the Safari and keyboard of a real iPhone, but not its speed, memory or network.
- Safari does not tell the HTTP status, so an error page with links on it is checked like any other. The report
  names the page it saw.
- `check` sees what is on the page when it loads. For menus and later steps in a form, use `run`.
- It stops touching after 120 controls or about two minutes, and opens the keyboard in at most 12 fields. The report
  says how many controls or fields were not checked, and how far down the page it got. Leaving some out does not
  fail the check. `--full` lifts these limits, for up to 20 minutes.
- A page that listens for `pointerdown` on `window`, in the capture phase, hears the touches before thumbready
  can hold them back. This is rare.
- A problem in the report means a finger ran into something. A clean report does not mean the design is good.

## Other tools

For a test suite in the browser, use [e2e](https://github.com/e2e-inc/e2e) or Playwright. We tried e2e on the bakery page above:
once a test clicks the order button, it names the badge on top. Both run pages in WebKit rather than in iOS Safari, which has no
iOS keyboard, toolbar or zoom on fields.

To automate a whole test suite on iOS, use [Appium](https://appium.io), or
[agent-browser](https://github.com/vercel-labs/agent-browser), which drives Safari through it. For native apps,
use AXe itself.

## Things we learned about Safari

Useful if you build something similar:

- A booted simulator publishes its Web Inspector socket: `xcrun simctl getenv <udid> RWI_LISTEN_SOCKET`.
- Do not scroll with JavaScript before a synthetic tap. Safari can send the click to where the element used to be.
- With the keyboard open in iOS 27, `visualViewport.offsetTop` can be hundreds of pixels off. In our measurements
  `pageTop - scrollY` matched the screen.
- Safari ignores `box-sizing: border-box` on date, time and month fields: with `width: 100%` they stick out by their padding. Only
  `appearance: none` stopped it in our measurements. `min-width: 0` and `max-width: 100%` did not.
- Safari does not notice touch listeners that are added to a page at rest, so touches never reach them. Change something
  on the page afterwards, such as adding and removing an element with a listener of its own.
- In a Safari that has just started, the first page has a window of 0 by 0 px for about a tenth of a second or more. Scripts that
  read `innerHeight` at load get 0. You will not see this on your own phone, where Safari is already running.
- Dragging down at the top of a page is pull-to-refresh, and the document you were measuring is gone.
- A drag that lifts while moving is a flick: 300 points of finger moved a page 506. Ending the stroke with a
  one-point wiggle, it moved 290.

## Development

```sh
pip install -e . pytest
pytest                                              # anywhere
THUMBREADY_SAFARI=1 pytest tests/test_safari.py     # on a Mac
```

A bug report is most useful with the `report.json` and a page that shows the problem. Written with
[Claude Code](https://claude.com/claude-code). MIT licensed; AXe is a separate program under the GPL, and is
downloaded, not included.
