import Plotly from 'plotly.js-gl3d-dist-min'
import type { Point, Topic } from './types'

const colors = ['#2864b9', '#15827a', '#a86a12', '#7054a5', '#a74766', '#53688b']
const html = (text: string) => text.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
const axis = (number: number) => ({
  title: { text: '分量 ' + number, font: { size: 12 } },
  showticklabels: false, zeroline: false, gridcolor: '#dce4ee',
  showbackground: true, backgroundcolor: '#f8fafe',
})

/** The WebGL bundle is loaded only after the reader selects the 3D projection. */
export async function mountMap3d(element: HTMLDivElement, points: Point[], topics: Topic[], pick: (point: Point) => void) {
  const leading = topics.slice(0,5)
  const ids = new Set(leading.map(topic => topic.topic_no))
  const traces = [...leading,undefined].map((topic,index) => {
    const group = points.filter(point => topic ? point.topic_no === topic.topic_no : !ids.has(point.topic_no))
    return {
      type:'scatter3d', mode:'markers', name:html(topic?.label || '其他方向'),
      x:group.map(point => point.x), y:group.map(point => point.y), z:group.map(point => point.z),
      text:group.map(point => html(point.title)), customdata:group.map(point => point.paper_id),
      hovertemplate:'%{text}<extra></extra>',
      marker:{ size:points.length > 2000 ? 3 : 4, color:colors[index], opacity:.7 },
      showlegend:false,
    }
  })
  try {
    const graph = await Plotly.newPlot(element,traces,{
      autosize:true, margin:{ l:0,r:0,t:3,b:0 },
      paper_bgcolor:'#fff', font:{ color:'#455d7d',family:'system-ui, sans-serif' },
      scene:{ xaxis:axis(1),yaxis:axis(2),zaxis:axis(3),aspectmode:'cube',dragmode:'orbit' },
    },{ displayModeBar:false, scrollZoom:true })
    if (!element.querySelector('canvas')) throw Error('WebGL is unavailable')
    const byId = new Map(points.map(point => [point.paper_id,point]))
    graph.on('plotly_click',event => {
      const record = byId.get(String(event.points[0]?.customdata || ''))
      if (record) pick(record)
    })
    const observer = new ResizeObserver(() => {
      if (element.isConnected && element.clientWidth) void Plotly.Plots.resize(element).catch(() => {})
    })
    observer.observe(element)
    return () => { observer.disconnect(); Plotly.purge(element) }
  } catch (error) {
    Plotly.purge(element)
    throw error
  }
}
