# FaceTime notification AX regression and microphone authorization

## Observed macOS behavior

On macOS 27.2 (build 26B123), an outgoing FaceTime Audio card was not actionable through AppleScript although the process had Accessibility access. Native ApplicationServices AX queries found this hierarchy:

```text
NotificationCenter / AXNotificationCenterBanner
  AXIdentifier: FACETIME_NOTIFICATION
  FaceTimeNotificationViewBridgeService / iOSContentGroup
    FaceTimeNotificationExtension / AXGroup
      AXChildren: kAXErrorNoValue (-25212)
      AXSize: 0 x 0
      AXPosition: non-finite
```

A direct AX hit test on the green button returned the enclosing remote content group, not a button with AXPress. Counting NotificationCenter windows succeeded but did not establish access to notification contents. NanoKVM OCR independently identified the pending card.

Enabling **System Settings > Accessibility > Keyboard > Full Keyboard Access** restored AX confirmation and hangup in a consented live test; speech was confirmed by the recipient. This is an observed workaround, not an officially acknowledged Apple fix.

Similar behavior on macOS Sequoia 15.4: [Late Night Software discussion](https://forum.latenightsw.com/t/cant-see-ui-hierarchy-of-facetime-notification-15-4-sequoia/5166). See Apple's [Full Keyboard Access instructions](https://support.apple.com/en-gb/guide/mac-help/mchlc06d1059/27/mac/27).

## Microphone TCC

A successful call produced an OS microphone-consent prompt during playback, attributed to the responsible secure-tunnel process. Authorization for one process tree is not authorization for the OpenClaw/Node process or an SSH shell. An updated executable can require renewed approval.

The controller queries Apple's [AVCaptureDevice authorizationStatus(for:)](https://developer.apple.com/documentation/avfoundation/avcapturedevice/authorizationstatus(for:)) for audio before rendering or opening a FaceTime URL. It does not record, request access, edit TCC, or automatically approve permission prompts. Not determined, denied, restricted and unknown statuses block dialing. Grant only the actual responsible application via Privacy & Security > Microphone, then rerun health from that same entry point. A positive read-only status does not independently prove a successful audio route or remote audio delivery.

## Routing and safety

Unlocked AX remains preferred when accessible. With a configured NanoKVM endpoint, disabled Full Keyboard Access or AX permission failure can select the verified visual path. A post-dial AX failure permits visual confirmation only for the explicit no-click outcome; ambiguous failure or timeout does not authorize another click or URL. Native CallServices idle and visual quiescence are required for configured visual recovery and cleanup. Without NanoKVM, AX users must resolve permissions and inspect their UI; native state probes may fail on unsupported OS versions.

MCP health reports microphone status, Full Keyboard Access, selected UI backend and AX diagnostic separately. Check the actual invoking context after OS, tunnel or Node updates. Async failures retain actionable permission codes. Inspect the terminal call result.
