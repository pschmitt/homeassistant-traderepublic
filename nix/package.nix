{
  lib,
  buildHomeAssistantComponent,
  home-assistant,
}:
let
  manifest = lib.importJSON ../custom_components/traderepublic/manifest.json;
  inherit (home-assistant) python3Packages;
in
buildHomeAssistantComponent {
  owner = "pschmitt";
  domain = "traderepublic";
  inherit (manifest) version;

  src = lib.fileset.toSource {
    root = ../.;
    fileset = ../custom_components;
  };

  dependencies = [
    python3Packages.websockets
    python3Packages.curl-cffi
  ];

  meta = {
    description = "Home Assistant custom component: Trade Republic";
    homepage = "https://github.com/pschmitt/homeassistant-traderepublic";
    changelog = "https://github.com/pschmitt/homeassistant-traderepublic/releases";
    license = lib.licenses.gpl3Only;
    platforms = lib.platforms.linux;
  };
}
