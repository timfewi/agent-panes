{
  lib,
  stdenvNoCC,
  clang,
  blood,
}:
stdenvNoCC.mkDerivation {
  pname = "agent-panes";
  version = "0.2.0";
  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ../package.blood
      ../package.lock
      ../LICENSE
      ../src
      ../integrations
    ];
  };
  nativeBuildInputs = [
    blood
    clang
  ];
  BLOOD_CC = "${clang}/bin/clang";
  BLOOD_TOOLCHAIN_AUTO = "0";
  BLOOD_OFFLINE = "1";
  buildPhase = ''
    runHook preBuild
    export HOME="$TMPDIR"
    mkdir -p build
    blood --frozen build --release -o build/agent-panes
    runHook postBuild
  '';
  doCheck = true;
  checkPhase = ''
    blood --frozen test --engine native
    build/agent-panes --demo --once --no-color > frame
    grep -F 'AGENTS' frame
    grep -F 'DIRECTORY' frame
  '';
  installPhase = ''
    install -Dm755 build/agent-panes "$out/bin/agent-panes"
    install -Dm644 LICENSE "$out/share/licenses/agent-panes/LICENSE"
    mkdir -p "$out/share/agent-panes"
    for file in integrations/*.conf; do
      substitute "$file" "$out/share/agent-panes/$(basename "$file")" \
        --replace-fail 'agent-panes ' "$out/bin/agent-panes "
    done
  '';
  meta = {
    mainProgram = "agent-panes";
    license = lib.licenses.mit;
    homepage = "https://github.com/timfewi/agent-panes";
    description = "Live agent, pane and repository picker for tmux and Kitty";
    platforms = [
      "x86_64-linux"
      "aarch64-linux"
    ];
  };
}
