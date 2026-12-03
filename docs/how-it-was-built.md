# How it was built

The project grew from a panel experiment into a browser-based editor with a native output path. The core design goal is to make the browser preview and runtime use the same scene composition while preserving a separate draft preview. This allows editing, source inspection and error recovery without requiring every operation to touch hardware.

Python owns scene state, source polling, rendering coordination and transport lifecycle. HTML/CSS provide the widgets and editor. The native panel protocol was adapted from the GPL TRCC Linux implementation, with its provenance and license preserved. AI tools assisted implementation and visual exploration; generated weather backgrounds are identified in the asset notices.

## One concrete release-preparation example

A loopback listener alone did not stop a browser page from another origin connecting to Studio's WebSocket or staging a file upload. A Chromium fixture with synthetic scene/media data reproduced both behaviors. The repair checks Origin before accepting the socket or staging media, then separately validates Host authorities for HTTP and WebSocket traffic. The same fixtures now observe rejection without receiving scene data or staging a file. Local programs remain part of the trusted local environment.

A second lesson came from asynchronous test boundaries. One slow-sender test asserted that fallback had completed after one second; a timed synthetic probe showed the first fallback acknowledgment at 1.027 seconds. Waiting for the actual acknowledgment retained the behavior check and removed the accidental scheduling assumption. Controlled predecessor-order probes exposed similar fixture races in source polling and initial frame accounting.

## Evidence and limits

Automated tests and browser fixtures use synthetic data and fake senders. They establish software behavior and error paths; they do not establish what appeared on a physical screen. The project's owner has confirmed macOS/panel operation, and final release acceptance must refer to the chosen candidate. The README screenshot is explicitly a simulated browser demonstration. Generated imagery is artwork rather than photographic evidence.

Future work is kept separate from the first release: wider hardware/platform coverage, a packaged desktop installer and a public extension distribution system need their own design and acceptance work.
