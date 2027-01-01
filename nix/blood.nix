{
  stdenvNoCC,
  stdenv,
  fetchurl,
  autoPatchelfHook,
}:
let
  release =
    {
      x86_64-linux = {
        arch = "x86_64";
        hash = "sha256-Y0cJpd89zqC2kirW1IxCbP6SmH8UV8ShPmeKtJFc8as=";
      };
      aarch64-linux = {
        arch = "arm64";
        hash = "sha256-23VckSod5UFSuhy3vrzAz3JmNWQW308p5lDfO66Wo4c=";
      };
    }
    .${stdenv.hostPlatform.system};
in
stdenvNoCC.mkDerivation rec {
  pname = "blood";
  version = "0.0.30";
  src = fetchurl {
    url = "https://github.com/anomalyco/blood/releases/download/v${version}/blood-${version}-linux-${release.arch}.tar.gz";
    inherit (release) hash;
  };
  sourceRoot = ".";
  nativeBuildInputs = [ autoPatchelfHook ];
  buildInputs = [ stdenv.cc.cc.lib ];
  dontStrip = true;
  dontAutoPatchelf = true;
  installPhase = ''
    mkdir -p "$out/bin" "$out/libexec/blood"
    cp -r blood std-store share LICENSE THIRD-PARTY-NOTICES.md UNICODE-LICENSE.txt "$out/libexec/blood/"
    ln -s "$out/libexec/blood/blood" "$out/bin/blood"
  '';
  postFixup = ''
    autoPatchelf "$out/libexec/blood/blood"
  '';
}
