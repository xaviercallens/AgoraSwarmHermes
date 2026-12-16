import Lake
open Lake DSL

package «agora_spec» where
  version := v!"0.1.0"

@[default_target]
lean_lib «AgoraSpec» where
  roots := #[`AgoraSpec]
