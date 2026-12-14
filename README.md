<div align="center">

# Phonepad

<img alt="Linux BlueZ" src="https://img.shields.io/badge/Linux-BlueZ-333333?logo=linux&logoColor=white">
<img alt="iPhone AirPlay" src="https://img.shields.io/badge/iPhone-AirPlay-1f1f1f?logo=apple&logoColor=white">
<img alt="Python 3" src="https://img.shields.io/badge/Python-3-3776AB?logo=python&logoColor=white">
<img alt="GTK 4" src="https://img.shields.io/badge/GTK-4-4A86CF?logo=gtk&logoColor=white">
<img alt="License MIT" src="https://img.shields.io/badge/License-MIT-3DA639">
<br>
<a href="https://github.com/hankest/phonepad/actions/workflows/check.yml"><img alt="check" src="https://github.com/hankest/phonepad/actions/workflows/check.yml/badge.svg"></a>

</div>

See your iPhone's screen on Linux and control it with your mouse and keyboard. Nothing to install on the phone.

## Install

1. Install what it needs.

   Arch:

   ```
   sudo pacman -S python-gobject gtk4 gst-plugins-base gst-plugins-good gst-plugins-bad gst-libav bluez avahi
   yay -S uxplay
   ```

   Fedora:

   ```
   sudo dnf install python3-gobject gtk4 gstreamer1-plugins-base gstreamer1-plugins-good gstreamer1-plugins-bad-free gstreamer1-plugin-openh264 bluez avahi uxplay
   ```

   Ubuntu 26.04 and Debian 14, or newer:

   ```
   sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-libav bluez avahi-daemon uxplay
   ```

   openSUSE Tumbleweed (UxPlay has to be [built from source](https://github.com/FDH2/UxPlay#readme)):

   ```
   sudo zypper install python3-gobject python3-gobject-Gdk typelib-1_0-Gtk-4_0 typelib-1_0-GstApp-1_0 gstreamer-plugins-good gstreamer-plugins-bad gstreamer-plugins-libav bluez avahi
   ```

   Older Ubuntu and Debian releases have a UxPlay that is too old. Build version 1.73 or newer from source there.

2. Start Bluetooth and Avahi, then install Phonepad.

   ```
   sudo systemctl enable --now bluetooth avahi-daemon
   git clone https://github.com/hankest/phonepad
   cd phonepad
   ./install.sh
   ```

`./install.sh remove` uninstalls it.

## Set up the phone (once)

1. Open Phonepad and click "Pair a new phone".
2. On the iPhone, open Settings > Bluetooth and tap your computer's name. Confirm the code on both.
3. Turn on Settings > Accessibility > Touch > AssistiveTouch, so the pointer shows.

## Use it

Open Phonepad, then pick it on the phone under Control Center > Screen Mirroring. Both need to be on the same Wi-Fi. The first time, click "Allow" in the window and pick Phonepad on the phone again. Phones you haven't allowed can't connect.

Click to tap, drag to swipe, scroll and type as usual. The buttons on the side open the home screen and the app switcher.

## Problems

- The pointer is off: move the mouse out of the picture and back in. On phones other than the iPhone 12, 13 and 14, start it with the screen size in points, like `phonepad --screen 430x932`. Leave the AssistiveTouch tracking speed at its default.
- Nothing moves: turn Bluetooth off and on in the phone's Settings.
- Phonepad isn't listed on the phone: check the Wi-Fi, and turn off any VPN on the phone.
- UxPlay stopped: close any other UxPlay that is running.
- Sound can take two seconds to start when a new video begins. This is a known bug.

Tested with an iPhone 13 (iOS 26.6) on Arch Linux. On the other distros, only the installation has been tested.

## License

MIT. The picture comes from [UxPlay](https://github.com/FDH2/UxPlay), a separate GPL-3.0 program.
