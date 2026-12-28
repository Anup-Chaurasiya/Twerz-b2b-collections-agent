import {build} from 'vite'
import {writeFileSync} from 'node:fs'
// Build the isolated offline review copy without touching dist or production routes.
const result = await build({build:{write:false,rollupOptions:{input:'ui01.html'}}})
const out = result.output
let html = out.find(x=>x.fileName==='ui01.html').source
html=html.replace(/<script .*?<\/script>/, '').replace(/<link .*?>/,'')
.replace('</head>',()=>'<style>'+out.find(x=>x.fileName.endsWith('.css')).source+'</style></head>')
.replace('</body>',()=>'<script type="module">'+out.find(x=>x.type==='chunk').code.replaceAll('</script','<\\/script')+'</script></body>')
writeFileSync('../../docs/redesign/ui01/preview.html',html)

