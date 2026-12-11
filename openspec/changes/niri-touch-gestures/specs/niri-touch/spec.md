# Spec Delta

## Purpose

Makes the touchscreen usable for window navigation in the niri session on hosts with the feature `touch-device`: multi-finger swipe gestures and automatic rotation of the built-in display in tablet mode, without affecting other hosts or sessions.

## ADDED Requirements

### Requirement: Swipe gestures in the niri session
In the niri session on a host with the feature `touch-device` and a touchscreen, swipes on the touchscreen SHALL trigger niri actions: three fingers to the left focus the column to the right, three fingers to the right the column to the left, three fingers up the workspace below, three fingers down the workspace above, and four fingers up toggle the overview.

#### Scenario: Three-finger swipe to the left
- **WHEN** the user swipes three fingers to the left on the touchscreen in a niri session
- **THEN** the focus moves to the column to the right

#### Scenario: Four-finger swipe up
- **WHEN** the user swipes four fingers up on the touchscreen in a niri session
- **THEN** the overview opens, and the same swipe again closes it

### Requirement: Gestures only in niri
The gesture and rotation services SHALL start only with the niri session and SHALL NOT run in GNOME, COSMIC or without a graphical session.

#### Scenario: GNOME login on a touch host
- **WHEN** the user logs in to GNOME on a host with `touch-device` and `niri`
- **THEN** neither the gesture service nor the rotation service runs

### Requirement: No effect without a touchscreen
On a host without the feature `touch-device` nothing of this capability SHALL be installed, linked or enabled. On a host with the feature but without a touchscreen device the gesture service SHALL end without error and without restarting.

#### Scenario: Host without touch-device
- **WHEN** `machine update` runs on a host with `niri` but without `touch-device`
- **THEN** no gesture or rotation unit, script or niri touch file is linked or enabled, and `lisgd` is not installed

#### Scenario: Touchscreen missing
- **WHEN** the niri session starts on a host with `touch-device` and no device with `ID_INPUT_TOUCHSCREEN=1`
- **THEN** the gesture service ends successfully, is not restarted, and the session works as before

### Requirement: Touchscreen access without the input group
The user of the active seat SHALL get read and write access to touchscreen devices, and to no other input devices, without being a member of the group `input`.

#### Scenario: Gestures as a normal user
- **WHEN** a user who is not in the group `input` logs in to niri on a host with `touch-device`
- **THEN** the gesture service can read the touchscreen, and the keyboard device stays inaccessible to that user

### Requirement: Rotation in tablet mode
In the niri session on a host with `touch-device`, the built-in display SHALL follow the accelerometer orientation while the device is in tablet mode, and SHALL return to its normal orientation and stop following it when tablet mode ends. External displays SHALL NOT be rotated.

#### Scenario: Turn in tablet mode
- **WHEN** the device is in tablet mode in a niri session and the user turns it to portrait
- **THEN** the built-in display rotates to portrait

#### Scenario: Back to laptop mode
- **WHEN** the device leaves tablet mode while the display is rotated
- **THEN** the built-in display returns to landscape and no longer follows the accelerometer

#### Scenario: Laptop mode tilted
- **WHEN** the device is not in tablet mode and is tilted sideways
- **THEN** the built-in display does not rotate

### Requirement: Input follows the rotation
While the built-in display is rotated, touches and pen input SHALL land at the touched position, and the swipe directions SHALL stay relative to the user's view.

#### Scenario: Swipe in portrait
- **WHEN** the display is rotated to portrait and the user swipes three fingers to the left as seen on the screen
- **THEN** the focus moves to the column to the right

#### Scenario: Tap in portrait
- **WHEN** the display is rotated and the user taps a button
- **THEN** the tapped button is activated
