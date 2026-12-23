import type { Dispatch, SetStateAction } from "react";
import type { Spec } from "../../lib/types";
import { PathPicker } from "../PathPicker";
import { Select } from "../ui";

const AUDIO_MODES = [
  { value: "generate", label: "语音生成（generate）" },
  { value: "forced", label: "沿用 guide 音轨（forced）" },
  { value: "file", label: "外部音频文件（file）" },
  { value: "none", label: "无音频（none）" },
] as const;

/**
 * Global audio mode for the whole board.
 *
 * A storyboard is one `tela render --shots`, so `--audio` is board-wide and
 * mirrors the workbench's four modes: generate / forced / file / none.
 * `file` stores its path in `spec.audio.path`; every mode keeps that path so
 * switching back and forth does not silently lose the picked file.
 */
export function AudioCard({
  spec,
  onChange,
}: {
  spec: Spec;
  onChange: Dispatch<SetStateAction<Spec>>;
}) {
  const mode = spec.audio?.mode ?? "generate";
  const known = AUDIO_MODES.some((item) => item.value === mode);
  const changeMode = (value: string) =>
    onChange((prev) => ({
      ...prev,
      audio: { ...(prev.audio ?? { path: "" }), mode: value as Spec["audio"]["mode"] },
    }));

  return (
    <section className="form-block" data-field="audio.mode">
      <div className="form-block-head">
        <h4>语音</h4>
        <span className="muted small">整板共用</span>
      </div>

      <label className="field">
        <span className="field-label">audio</span>
        <Select value={mode} onChange={(event) => changeMode(event.target.value)} aria-describedby="storyboard-audio-hint">
          {!known && <option value={mode}>{mode}（当前值）</option>}
          {AUDIO_MODES.map((item) => (
            <option key={item.value} value={item.value}>
              {item.label}
            </option>
          ))}
        </Select>
        <span className="field-hint" id="storyboard-audio-hint">
          {mode === "none"
            ? "不生成音频，整板输出无声视频。"
            : mode === "forced"
              ? "沿用 guide 视频或参考音频里的音轨；全局参考里至少要有一个带声音的素材。"
              : mode === "file"
                ? "使用下面选择的外部音频文件作为整板音轨。"
                : "按镜头提示词生成语音与环境声。台词用 <d>[Chinese] …</d> 包起来。"}
        </span>
      </label>

      {mode === "file" && (
        <label className="field" data-field="audio.path">
          <span className="field-label">外部音频</span>
          <PathPicker
            kind="file"
            value={spec.audio?.path ?? ""}
            onChange={(value) =>
              onChange((prev) => ({
                ...prev,
                audio: { ...(prev.audio ?? { mode: "file" }), path: value },
              }))
            }
            filters={[{ label: "音频", pattern: "*.wav;*.mp3;*.flac;*.m4a;*.aac;*.ogg;*.opus" }]}
          />
          <span className="field-hint">未选择文件时整板不会附加音频轨。</span>
        </label>
      )}
    </section>
  );
}
