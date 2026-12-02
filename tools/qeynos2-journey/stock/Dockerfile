# The stock RoF2 client's runtime: Wine, DXVK on software Vulkan (lavapipe), Xvfb and xdotool. No client files.
# Built with the system Docker daemon (apt needs the network), then loaded into the journey daemon:
#   docker build -t eqemu-stock-client:1 tools/qeynos2-journey/stock
#   docker save -o /private/eqemu-stock-client-1.tar eqemu-stock-client:1
#   scripts/qeynos2-journey prepare-image --archive /private/eqemu-stock-client-1.tar --image eqemu-stock-client:1
# Resolved on 2026-12-02: Wine 10.0, DXVK 2.6, Mesa 25.0.7.
FROM debian:trixie-slim
ENV DEBIAN_FRONTEND=noninteractive
RUN dpkg --add-architecture i386 && apt-get update && \
    apt-get install -y --no-install-recommends \
      wine wine64 wine32:i386 \
      libgl1 libgl1:i386 libglx-mesa0 libglx-mesa0:i386 libgl1-mesa-dri libgl1-mesa-dri:i386 \
      dxvk dxvk-wine32 mesa-vulkan-drivers mesa-vulkan-drivers:i386 libvulkan1 libvulkan1:i386 \
      xvfb xauth xfonts-base fonts-liberation xdotool x11-apps imagemagick procps cabextract && \
    rm -rf /var/lib/apt/lists/*
