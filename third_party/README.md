# Upstream boundary

MeshPay-owned Python code is under `meshpay/`. The upstream Mininet-WiFi fork (`mn_wifi/`), Git submodules (`mininet/`, `hostap/`, `iw/`), and upstream packaging/build infrastructure remain at their required root paths. They are dependencies, not part of the routing contribution. Do not relocate or modify them without separately verifying install, submodule and native-build compatibility. The custom radio patch lives under `meshpay/network/wifi6/native/` and is moved byte-for-byte; future routing changes should not change its contents.
