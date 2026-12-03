import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'
import './style.css'
import './star-pop.css'
import Portal from './Portal.vue'
createApp(Portal).use(ElementPlus).mount('#portal')
