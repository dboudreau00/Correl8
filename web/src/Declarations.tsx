import type * as T from '../contract/types'
import { date, Form, Panel, Popup, request } from './core'
type Declaration = T.Settings['declarations'][number]
const Words = ({ d }: { d: Declaration }) => (
  <label>
    <span className={d.value ? '' : 'hidden'}>{d.value ? 'Declaration' : d.label}</span>
    <textarea
      required
      name="value"
      maxLength={2000}
      defaultValue={d.value || ''}
      data-step={d.value ? undefined : 'declare'}
    />
  </label>
)
// Declared once, it stands until somebody changes it, and nobody changes it without having read it.
function Change({ d, close }: { d: Declaration; close: () => void }) {
  return (
    <Form
      label="Replace declaration"
      done={close}
      save={async (v) => {
        if (v.value.trim() !== d.value)
          await request('/settings/declarations', { key: d.key, value: v.value, replaces: d.at })
      }}
    >
      <div className="warning">
        This takes the place of what {d.by?.name} declared on {date(d.at)}. The old words stay in the history.
      </div>
      <Words d={d} />
      <small>{d.help}</small>
    </Form>
  )
}
export function Declarations({ rows }: { rows: Declaration[] }) {
  return (
    <div className="stack">
      {rows.map((d) => (
        <Panel
          key={d.key}
          title={
            <>
              {d.label}{' '}
              {d.key !== 'LAWFUL_BASIS' && !d.value && <small>Needed before files are accepted.</small>}
            </>
          }
          action={
            d.value && (
              <Popup
                title={d.label}
                label={
                  <>
                    Change<span className="hidden"> {d.label}</span>
                  </>
                }
              >
                {(close) => <Change d={d} close={close} />}
              </Popup>
            )
          }
        >
          <div className="pad stack">
            <p>{d.help}</p>
            {d.value ? (
              <>
                <p className="pre">{d.value}</p>
                <small>
                  {d.by?.name}, {date(d.at)}
                </small>
              </>
            ) : (
              <Form
                label={'Declare ' + d.label.toLowerCase()}
                save={(v) => request('/settings/declarations', { key: d.key, value: v.value })}
              >
                <Words d={d} />
              </Form>
            )}
          </div>
        </Panel>
      ))}
    </div>
  )
}
