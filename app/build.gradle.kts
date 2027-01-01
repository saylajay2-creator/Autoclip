plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}

// -Pabi=x86_64 makes the build for the test emulator
val abi = (findProperty("abi") as String?) ?: "arm64-v8a"

android {
    namespace = "app.autoclip"
    compileSdk = 35
    defaultConfig {
        applicationId = "app.autoclip"
        minSdk = 29
        targetSdk = 34
        versionCode = ((findProperty("buildNumber") as String?) ?: "1").toInt()
        versionName = "1.0.$versionCode"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        ndk { abiFilters += abi }
    }
    signingConfigs {
        create("app") {
            // public on purpose: it only lets a new build install over the old one
            storeFile = file("autoclip.keystore")
            storePassword = "autoclip"
            keyAlias = "autoclip"
            keyPassword = "autoclip"
        }
    }
    buildTypes {
        release { isMinifyEnabled = false; signingConfig = signingConfigs["app"] }
        debug { signingConfig = signingConfigs["app"] }
    }
    testBuildType = "release"
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { compose = true }
    // the video and AI programs have to be real files on the phone to be started
    packaging { jniLibs { useLegacyPackaging = true; keepDebugSymbols += "**/*.so" } }
    lint { checkReleaseBuilds = false }
}

chaquopy { defaultConfig { version = "3.12" } }

dependencies {
    implementation(platform("androidx.compose:compose-bom:2024.10.01"))
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("com.google.mlkit:face-detection:16.1.7")      // the model is inside the app, so it works offline
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test:rules:1.6.1")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
    androidTestImplementation("androidx.test.uiautomator:uiautomator:2.3.0")
}
