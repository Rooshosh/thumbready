---
name: thumbready
description: Check a web page in real iOS Safari with real touches and the software keyboard. Use after changing a page people open on a phone, or when someone reports that something cannot be tapped, zooms, slides sideways or hides behind the keyboard on iPhone. Needs a Mac with Xcode.
---

# Check a page in real mobile Safari

1. Serve the page and run `thumbready check URL --keep --out DIR`. `localhost` works.
   Exit 0: nothing in the way. Exit 1: problems found. Exit 2: the check itself could not run; read the message.
2. Read `DIR/report.json`. For each finding with `"level": "problem"`, open its `shot` and look. The boxes are
   in screen points; `device.points` gives the screen size.
3. Fix the cause in the page and run the check again.
4. Run `thumbready down` when finished.

If everything is covered by one element, it is probably a cookie banner or dialog. Decide whether that is what
visitors should meet. To check the page behind it, write a steps file that closes it and pass `--before FILE`.

`check` does not open menus or submit forms. For anything behind a click, write steps and use
`thumbready run FILE --keep` (`thumbready run --help` lists them). A false `expect JAVASCRIPT` fails the run.

Say which device was checked and, if `counts.stopped_at` is present, how far down the page the check got (percent).
If `counts.found` exceeds `counts.touched`, or `counts.fields_found` exceeds `counts.fields`, say how many were not checked.
To check all of a long page, run it again with `--full`; that can take many minutes.
A note is advice: report it, and do not redesign the page over it unasked.
