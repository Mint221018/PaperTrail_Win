declare module 'plotly.js-gl3d-dist-min' {
  type PlotElement = HTMLDivElement & {
    on: (event: 'plotly_click', handler: (event: { points: { customdata: unknown }[] }) => void) => void
  }
  const plotly: {
    newPlot: (element: HTMLDivElement, traces: object[], layout: object, config: object) => Promise<PlotElement>
    purge: (element: HTMLDivElement) => void
    Plots: { resize: (element: HTMLDivElement) => Promise<unknown> }
  }
  export default plotly
}
