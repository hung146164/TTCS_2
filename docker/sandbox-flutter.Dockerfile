FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    ANDROID_HOME=/sdks/android \
    ANDROID_SDK_ROOT=/sdks/android \
    FLUTTER_HOME=/sdks/flutter \
    FLUTTER_SUPPRESS_ANALYTICS=true \
    CI=true \
    HOME=/home/sandbox \
    PUB_CACHE=/opt/flutter_seed_cache/pub-cache \
    GRADLE_USER_HOME=/opt/flutter_seed_cache/gradle \
    GRADLE_OPTS="-Xmx1536m -Dorg.gradle.daemon=false -Dorg.gradle.workers.max=2" \
    PATH="/sdks/flutter/bin:/sdks/flutter/bin/cache/dart-sdk/bin:/sdks/android/cmdline-tools/latest/bin:/sdks/android/platform-tools:${PATH}"

# 1. Install minimal JDK + tools over IPv4 using fast SG mirror (no bloated Chrome/NDK/clang)
#    and create uid=1000 user `sandbox` BEFORE downloading SDKs to avoid a slow multi-GB chown copy-up layer!
RUN sed -i 's|http://deb.debian.org/debian$|http://mirror.sg.gs/debian|g' /etc/apt/sources.list.d/debian.sources 2>/dev/null || true \
    && apt-get -o Acquire::ForceIPv4=true update \
    && apt-get -o Acquire::ForceIPv4=true install -y --no-install-recommends \
        default-jdk-headless \
        git \
        curl \
        unzip \
        xz-utils \
        ca-certificates \
        libglu1-mesa \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory '*' \
    && if id -u 1000 >/dev/null 2>&1; then \
         OLD_USER=$(id -nu 1000); \
         if [ "$OLD_USER" != "sandbox" ]; then \
           usermod -l sandbox -d /home/sandbox -m "$OLD_USER" || true; \
           groupmod -n sandbox "$OLD_USER" 2>/dev/null || true; \
         fi; \
       else \
         useradd -m -u 1000 sandbox; \
       fi \
    && mkdir -p /home/sandbox /workspaces /flutter-cache /opt/flutter_template /opt/flutter_seed_cache/pub-cache /opt/flutter_seed_cache/gradle /sdks/android/cmdline-tools /sdks/flutter \
    && chown -R 1000:1000 /home/sandbox /workspaces /flutter-cache /opt/flutter_template /opt/flutter_seed_cache /sdks

USER 1000

# 2. Install Android Command-Line Tools + minimal SDK directly as uid=1000 (from dl.google.com over IPv4)
RUN curl -4fsSL --retry 5 --retry-delay 3 \
        https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip \
        -o /tmp/cmdline-tools.zip \
    && unzip -q /tmp/cmdline-tools.zip -d /tmp/cmdline-extract \
    && mv /tmp/cmdline-extract/cmdline-tools /sdks/android/cmdline-tools/latest \
    && rm -rf /tmp/cmdline-tools.zip /tmp/cmdline-extract \
    && yes | sdkmanager --sdk_root=/sdks/android --licenses >/dev/null \
    && sdkmanager --sdk_root=/sdks/android \
        "platform-tools" \
        "platforms;android-35" \
        "build-tools;35.0.0"

# 3. Install Flutter stable via shallow git clone + precache ONLY Web & Android engines directly as uid=1000
RUN git clone --depth 1 -b stable https://github.com/flutter/flutter.git /sdks/flutter \
    && flutter --disable-analytics \
    && flutter precache --web --android --no-ios --no-linux --no-macos --no-windows --no-fuchsia

# 4. Pre-warm Flutter template + Pub & Android Debug APK Gradle/AGP/Kotlin cache inside the image
#    (Web/CanvasKit engine is already cached by `flutter precache --web`, so skip redundant test/web build!)
RUN flutter config --enable-web --no-analytics \
    && flutter create --platforms=android,web --org=com.aiorchestrator --project-name=app_template /opt/flutter_template \
    && sed -i '/ndkVersion/d' /opt/flutter_template/android/app/build.gradle* \
    && printf '\norg.gradle.daemon=false\norg.gradle.workers.max=2\n' >> /opt/flutter_template/android/gradle.properties \
    && cd /opt/flutter_template \
    && export GRADLE_OPTS="${GRADLE_OPTS} -Djava.net.preferIPv4Stack=true" \
    && flutter pub get \
    && flutter build apk --debug --no-pub \
    && rm -rf /opt/flutter_template/build

WORKDIR /workspaces
