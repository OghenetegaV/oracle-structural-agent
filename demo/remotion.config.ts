import { Config } from "@remotion/cli/config";

// Render with the Edge that Windows already has (no Chrome download needed).
Config.setBrowserExecutable("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe");
Config.setVideoImageFormat("jpeg");
Config.setJpegQuality(95);
Config.setCodec("h264");
Config.setCrf(16);
Config.setPixelFormat("yuv420p");
Config.setConcurrency(4);
