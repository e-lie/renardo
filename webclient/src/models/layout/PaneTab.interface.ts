export type PaneComponentType = 'ColorPicker' | 'TextArea' | 'CodeEditor' | 'TopMenu' | 'ClockDisplay' | 'ActivePlayersDisplay' | 'ProjectExplorerTab' | 'TutorialTab' | 'MusicExampleTab' | 'UserDirectoryExplorerTab' | 'CodeExecConsole'

export interface PaneTabInterface {
  id: string
  title: string
  componentType: PaneComponentType
  componentId: string
  closable: boolean
  active: boolean
}
