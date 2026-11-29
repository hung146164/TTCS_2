FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive \
    ANDROID_HOME=/opt/android-sdk \
    ANDROID_SDK_ROOT=/opt/android-sdk \
    ANDROID_AVD_HOME=/opt/android-avd \
    PATH="/opt/android-sdk/cmdline-tools/latest/bin:/opt/android-sdk/platform-tools:/opt/android-sdk/emulator:${PATH}"

# 1. Install minimal KVM headless Android Emulator runtime dependencies
RUN apt-get -o Acquire::ForceIPv4=true update \
    && apt-get -o Acquire::ForceIPv4=true install -y --no-install-recommends \
        ca-certificates \
        curl \
        unzip \
        socat \
        openjdk-17-jre-headless \
        libpulse0 \
        libgl1 \
        libnss3 \
        libxcomposite1 \
        libxcursor1 \
        libxi6 \
        libxtst6 \
        libasound2 \
        libxkbfile1 \
        libxcb-cursor0 \
        libbsd0 \
        cpu-checker \
    && rm -rf /var/lib/apt/lists/*

# 2. Install official Android Command-Line Tools, Platform-Tools, Emulator & Android 13 (API 33) x86_64 image
# (google_apis;x86_64 includes libndk_translation for running arm64-v8a APKs on x86_64 KVM hosts!)
RUN mkdir -p /opt/android-sdk/cmdline-tools /opt/android-avd \
    && curl -4fsSL --retry 5 --retry-delay 3 \
        https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip \
        -o /tmp/cmdline-tools.zip \
    && unzip -q /tmp/cmdline-tools.zip -d /tmp/cmdline-extract \
    && mv /tmp/cmdline-extract/cmdline-tools /opt/android-sdk/cmdline-tools/latest \
    && rm -rf /tmp/cmdline-tools.zip /tmp/cmdline-extract \
    && yes | sdkmanager --sdk_root=/opt/android-sdk --licenses >/dev/null \
    && sdkmanager --sdk_root=/opt/android-sdk \
        "platform-tools" \
        "emulator" \
        "platforms;android-33" \
        "system-images;android-33;google_apis;x86_64" \
    && echo "no" | avdmanager create avd \
        --force \
        --name qa_pixel \
        --package "system-images;android-33;google_apis;x86_64" \
        --device "pixel_6" \
    && printf '\nhw.keyboard=yes\nhw.gpu.enabled=yes\nhw.gpu.mode=swiftshader_indirect\nhw.ramSize=2048\nvm.heapSize=512\ndisk.dataPartition.size=4096M\nhw.audioInput=yes\nhw.audioOutput=yes\n' \
        >> /opt/android-avd/qa_pixel.avd/config.ini

COPY docker/android-emulator-entrypoint.sh /usr/local/bin/android-emulator-entrypoint.sh
RUN chmod +x /usr/local/bin/android-emulator-entrypoint.sh

EXPOSE 5556

HEALTHCHECK --interval=10s --timeout=5s --start-period=60s --retries=18 \
    CMD adb -s emulator-5554 shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' | grep -qx '1'

ENTRYPOINT ["/usr/local/bin/android-emulator-entrypoint.sh"]
