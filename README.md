# Phonepad

See your iPhone's screen on Linux and control it with your mouse and keyboard. Nothing to install on the phone.

## Install

On Arch:

```
sudo pacman -S python-gobject gtk4 gst-plugins-base gst-plugins-good gst-plugins-bad gst-libav bluez avahi
yay -S uxplay
sudo systemctl enable --now bluetooth avahi-daemon

git clone https://github.com/hankest/phonepad
cd phonepad
./install.sh
```

Other distros need the same packages and UxPlay 1.73 or newer. `./install.sh remove` uninstalls it.

## Set up the phone (once)

1. Open Phonepad and click "Pair a new phone".
2. On the iPhone, open Settings > Bluetooth and tap your computer's name. Confirm the code on both.
3. Turn on Settings > Accessibility > Touch > AssistiveTouch, so the pointer shows.

## Use it

Open Phonepad, then pick it on the phone under Control Center > Screen Mirroring. Both need to be on the same Wi-Fi.

Click to tap, drag to swipe, scroll and type as usual. The buttons on the side open the home screen and the app switcher.

## Problems

- The pointer is off: move the mouse out of the picture and back in. On phones other than the iPhone 12, 13 and 14, start it with the screen size in points, like `phonepad --screen 430x932`. Leave the AssistiveTouch tracking speed at its default.
- Nothing moves: turn Bluetooth off and on in the phone's Settings.
- Phonepad isn't listed on the phone: check the Wi-Fi, and turn off any VPN on the phone.
- Sound can take two seconds to start when a new video begins. This is a known bug.

Anyone on the same Wi-Fi can mirror to Phonepad while it's open, so close it when you're done.

Tested with an iPhone 13 (iOS 26.6) on Arch Linux.

## License

MIT. The picture comes from [UxPlay](https://github.com/FDH2/UxPlay), a separate GPL-3.0 program.
