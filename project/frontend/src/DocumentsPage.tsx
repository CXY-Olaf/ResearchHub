import DocumentLibrary from './DocumentLibrary'
import HelpHint from './HelpHint'

export default function DocumentsPage() {
  return <section className="downloads-workspace"><header className="page-heading"><div className="documents-page-title"><h1>文档库</h1><HelpHint label="文档库">管理粗读、精读和导入文件。使用类型筛选查找文件，可新增、重命名、删除或恢复文档。</HelpHint></div></header><DocumentLibrary /></section>
}
