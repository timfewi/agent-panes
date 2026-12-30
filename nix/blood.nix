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
        hash = "sha256-SNhVlUCDERKuNdVpnbmQ7sUXZWbu6OOsKVBf005iweY=";
      };
      aarch64-linux = {
        arch = "arm64";
        hash = "sha256-Xft1E8lRuAaqMsr2wr/t79B+UJVxY0Yk9fJwYq0hmHA=";
      };
    }
    .${stdenv.hostPlatform.system};
in
stdenvNoCC.mkDerivation rec {
  pname = "blood";
  version = "0.0.26";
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
