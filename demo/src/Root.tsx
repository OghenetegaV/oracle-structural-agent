import { Composition, staticFile } from "remotion";
import { Demo, demoLength, type DemoProps } from "./Demo";
import { FPS } from "./theme";

// One composition per recorded demo (public/<id>/: screen.mp4, timeline.json, voice.json, script.json, *.mp3).
const DEMOS = ["rename-grid", "agent-demo"];

const load = async (id: string) => {
  const get = async (f: string) => (await fetch(staticFile(`${id}/${f}`))).json();
  const [timeline, voice, script] = await Promise.all([get("timeline.json"), get("voice.json"), get("script.json")]);
  return { id, timeline, voice, script };
};

export const Root: React.FC = () => (
  <>
    {DEMOS.map((id) => (
      <Composition
        key={id}
        id={id}
        component={Demo}
        width={1920}
        height={1080}
        fps={FPS}
        durationInFrames={FPS * 10}
        defaultProps={{ id } as DemoProps}
        calculateMetadata={async ({ props }) => {
          const data = await load(props.id);
          return { props: { ...props, ...data }, durationInFrames: Math.ceil(demoLength(data.timeline) * FPS) };
        }}
      />
    ))}
  </>
);
