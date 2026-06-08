import 'dotenv/config'
import express from 'express'
import cors from 'cors'
import { healthRouter } from './routes/health'

const app = express()
const PORT = process.env.PORT ?? 3001

app.use(cors())
app.use(express.json())

app.use('/api', healthRouter)

app.listen(PORT, () => {
  console.log(`{{APP_NAME}} backend running on http://localhost:${PORT}`)
})
