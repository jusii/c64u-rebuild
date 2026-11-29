# Stamps of the Wi-Fi module firmware in the official 1.2.1 update file.
# The module image carries its version and the compile time of two files:
# the application descriptor (12:20:00) and the bootloader (12:20:06), UTC.
REPRO_ESP_VERSION    := 1.2.1
REPRO_ESP_EPOCH_APP  := 1794054000
REPRO_ESP_EPOCH_BOOT := 1794054006
# The image also holds a hash of its ELF file, and the ELF file names the
# directory it was built in. The official one was built here:
REPRO_ESP_ROOT       := /__w/commodore/commodore
